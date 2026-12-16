"""Relay-owned metadata reaches the operator without copying SMTP credentials into the API."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from sbam_api.email.smtp_status import MailStatusUnavailableError, publish, read
from sbam_contracts.mail_status import MailConfigurationSnapshot
from sbam_workers.email_relay import relay
from sbam_workers.mail.config import SmtpConfigError
from sbam_workers.settings import WorkerSettings
from test_rbac import Harness

PASSWORD = "synthetic-smtp-password"  # noqa: S105


@pytest.fixture
def smtp_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    env = {
        "SBAM_SMTP_HOST": "smtp.example.test",
        "SBAM_SMTP_FROM": "sender@example.test",
        "SBAM_SMTP_USER": "synthetic-mailer",
        "SBAM_SMTP_PASSWORD": PASSWORD,
        "SBAM_SMTP_SECURITY": "starttls",
        "SBAM_SMTP_RELAY": "false",
        "SBAM_SMTP_STATUS_PATH": str(tmp_path / "configuration.json"),
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env


def test_relay_validates_then_projects_only_flags_and_api_never_needs_credentials(
    smtp_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = relay.transport_from(cast(WorkerSettings, SimpleNamespace(sbam_env="production")))
    assert transport is not None
    path = Path(smtp_env["SBAM_SMTP_STATUS_PATH"])
    snapshot = read(path)
    assert snapshot.configured and snapshot.host_set and snapshot.from_set
    raw = path.read_text()
    assert set(json.loads(raw)) == {
        "schema_version",
        "host_set",
        "from_set",
        "configured",
        "observed_at",
    }
    for value in (PASSWORD, "smtp.example.test", "sender@example.test", "synthetic-mailer"):
        assert value not in raw
    for name in ("SBAM_SMTP_HOST", "SBAM_SMTP_FROM", "SBAM_SMTP_USER", "SBAM_SMTP_PASSWORD"):
        monkeypatch.delenv(name)
    h = Harness(tmp_path)
    root = h.realm.token(tenant_id=None, realm_access={"roles": ["super-admin"]})
    result = h.call("GET", "/admin/smtp/status", root)
    assert result.status_code == 200, result.text
    assert result.json()["configured"] is True
    assert result.headers["Cache-Control"] == "no-store"
    assert h.call("GET", "/admin/smtp/status", h.admin_a()).status_code == 403


def test_invalid_settings_replace_previously_valid_projection(
    smtp_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = cast(WorkerSettings, SimpleNamespace(sbam_env="production"))
    relay.transport_from(settings)
    monkeypatch.delenv("SBAM_SMTP_PASSWORD")
    with pytest.raises(SmtpConfigError):
        relay.transport_from(settings)
    snapshot = read(Path(smtp_env["SBAM_SMTP_STATUS_PATH"]))
    assert not snapshot.configured and snapshot.host_set and snapshot.from_set


def test_missing_host_is_an_observed_unconfigured_relay(
    smtp_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SBAM_SMTP_HOST")
    assert (
        relay.transport_from(cast(WorkerSettings, SimpleNamespace(sbam_env="production"))) is None
    )
    assert not read(Path(smtp_env["SBAM_SMTP_STATUS_PATH"])).configured


def test_status_write_failure_does_not_stop_email_or_leak_settings(
    smtp_env: dict[str, str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("SBAM_SMTP_STATUS_PATH", "/missing-parent/configuration.json")
    assert (
        relay.transport_from(cast(WorkerSettings, SimpleNamespace(sbam_env="production")))
        is not None
    )
    assert "publication unavailable" in caplog.text
    assert PASSWORD not in caplog.text and smtp_env["SBAM_SMTP_HOST"] not in caplog.text


@pytest.mark.parametrize(
    "fault",
    ["missing", "stale", "future", "symlink", "shared", "oversized", "extra", "inconsistent"],
)
def test_untrusted_or_unavailable_projection_is_not_reported_as_configuration(
    fault: str, tmp_path: Path
) -> None:
    path = tmp_path / "configuration.json"
    now = datetime.now(UTC)
    snapshot = MailConfigurationSnapshot(
        host_set=True, from_set=True, configured=True, observed_at=now
    )
    publish(path, snapshot)
    if fault == "missing":
        path.unlink()
    elif fault == "stale":
        publish(path, snapshot.model_copy(update={"observed_at": now - timedelta(seconds=121)}))
    elif fault == "future":
        publish(path, snapshot.model_copy(update={"observed_at": now + timedelta(seconds=1)}))
    elif fault == "symlink":
        target = tmp_path / "other.json"
        path.rename(target)
        path.symlink_to(target)
    elif fault == "shared":
        path.chmod(0o640)
    elif fault == "oversized":
        path.write_text(" " * 4097)
    elif fault == "extra":
        path.write_text(snapshot.model_dump_json()[:-1] + ',"password":"synthetic"}')
    elif fault == "inconsistent":
        publish(path, snapshot.model_copy(update={"host_set": False}))
    with pytest.raises(MailStatusUnavailableError):
        read(path, now=now)


def test_missing_projection_is_a_recoverable_503_not_unconfigured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SBAM_SMTP_STATUS_PATH", str(tmp_path / "missing.json"))
    h = Harness(tmp_path)
    root = h.realm.token(tenant_id=None, realm_access={"roles": ["super-admin"]})
    result = h.call("GET", "/admin/smtp/status", root)
    assert result.status_code == 503
    assert result.json()["code"] == "SERVICE_UNAVAILABLE"
    assert str(tmp_path) not in result.text
