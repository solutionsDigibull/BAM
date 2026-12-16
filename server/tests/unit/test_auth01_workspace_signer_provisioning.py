"""AUTH-01/HOST-01: workspace-context-key provisioning never crashes the whole app.

`default_auth` builds the `WorkspaceSigner` from `workspace_context_key`. A missing key, or one
that is set but too short/malformed, must leave the REST of the application serving (every other
router, health checks, everything) -- only the workspace-selection endpoints are affected, and only
at the router layer (`identity.workspace_router._signer_or_fail_closed`, covered in
`tests/api/test_workspace_selection.py`). This file is the narrower, dependency-free check that
`default_auth` itself degrades to `workspace_signer=None` instead of raising.
"""

import logging
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from sbam_api.core.settings import load_settings
from sbam_api.main import default_auth

VALID = {
    "DATABASE_URL": "postgresql://sbam:s3cret@db:5432/sbam",
    "TEMPORAL_HOST": "temporal:7233",
    "KEYCLOAK_ISSUER": "http://keycloak:8080/realms/sbam",
    "KEYCLOAK_AUDIENCE": "sbam-api",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    monkeypatch.chdir(tmp_path)  # no stray .env
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    return monkeypatch


def _app() -> FastAPI:
    app = FastAPI()
    app.state.settings = None  # default_auth itself never reads this; create_app sets it first
    return app


def test_auth01_no_key_set_selection_on_by_default_signer_is_none_no_crash(
    env: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    settings = load_settings()
    assert settings.workspace_selection == "on"  # the new default
    assert settings.workspace_context_key is None
    with caplog.at_level(logging.ERROR):
        auth = default_auth(_app(), settings)  # must not raise
    assert auth.workspace_signer is None
    assert any("workspace_context_key is unset" in r.message for r in caplog.records)


def test_auth01_malformed_key_logs_and_degrades_instead_of_crashing_the_app(
    env: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    env.setenv("WORKSPACE_CONTEXT_KEY", "too-short")  # WorkspaceSigner requires >= 32 bytes
    settings = load_settings()
    with caplog.at_level(logging.ERROR):
        auth = default_auth(_app(), settings)  # must not raise, must not crash create_app
    assert auth.workspace_signer is None
    assert any("workspace_context_key is set but invalid" in r.message for r in caplog.records)


def test_auth01_a_valid_key_builds_a_working_signer(env: pytest.MonkeyPatch) -> None:
    env.setenv("WORKSPACE_CONTEXT_KEY", "k" * 64)  # openssl rand -hex 32 shape
    settings = load_settings()
    auth = default_auth(_app(), settings)
    assert auth.workspace_signer is not None
    token = auth.workspace_signer.mint(
        sid="s", subject="u", tenant_id=uuid.uuid4(), user_id=uuid.uuid4()
    )
    assert auth.workspace_signer.verify(token) is not None


def test_auth01_selection_explicitly_off_with_no_key_logs_nothing(
    env: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An operator who deliberately turns the feature off should see a quiet boot, not an error
    log about a key they never meant to provision."""
    env.setenv("WORKSPACE_SELECTION", "off")
    settings = load_settings()
    with caplog.at_level(logging.ERROR):
        auth = default_auth(_app(), settings)
    assert auth.workspace_signer is None
    assert not any("workspace_context_key" in r.message for r in caplog.records)
