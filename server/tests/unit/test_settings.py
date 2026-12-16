"""E1.3-T07: the app refuses to start with missing or invalid settings."""

import base64
import os
from pathlib import Path

import pytest
from sbam_api.core.settings import SettingsError, load_settings

VALID = {
    "DATABASE_URL": "postgresql://sbam:s3cret@db:5432/sbam"
    "?sslmode=verify-full&sslrootcert=/etc/sbam/postgres-ca.pem",
    "STORAGE_ROOT": "/data/storage",
    "TEMPORAL_HOST": "temporal:7233",
    "KEYCLOAK_ISSUER": "http://keycloak:8080/realms/sbam",
    "KEYCLOAK_AUDIENCE": "sbam-api",
    # DIG-5: a deployed environment refuses a localhost upload address
    "TUSD_PUBLIC_URL": "https://portal.example.com/files/",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    monkeypatch.chdir(tmp_path)  # no stray .env
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    # a deployed environment needs the keys that encrypt stored secrets (#764): a real one here
    monkeypatch.setenv("SECRETS_KEYS", "*k1:" + base64.b64encode(bytes(range(32))).decode())
    monkeypatch.setenv(
        "DB_ROUTING", "on"
    )  # a deployed environment requires per-tenant routing (A3)
    monkeypatch.setenv(
        "JOINED_COMMANDS", "required"
    )  # ...and joined customer commands (2026-12-14)
    return monkeypatch


def test_e1_3_t07_valid_settings_load(env: pytest.MonkeyPatch) -> None:
    settings = load_settings()
    assert settings.temporal_host == "temporal:7233"
    assert settings.max_body_bytes == 10 * 1024 * 1024


def test_e1_3_t07_missing_database_url_fails_clearly(env: pytest.MonkeyPatch) -> None:
    env.delenv("DATABASE_URL")
    with pytest.raises(SettingsError, match="DATABASE_URL"):
        load_settings()


def test_e1_3_t07_invalid_values_named_but_not_echoed(env: pytest.MonkeyPatch) -> None:
    env.setenv("TEMPORAL_HOST", "no-port-here")
    env.setenv("KEYCLOAK_ISSUER", "not a url")
    with pytest.raises(SettingsError) as info:
        load_settings()
    message = str(info.value)
    assert "TEMPORAL_HOST" in message and "KEYCLOAK_ISSUER" in message
    assert "s3cret" not in message and "no-port-here" not in message


@pytest.mark.parametrize("sbam_env", ["production", "staging", "PRODUCTION", "prod"])
def test_e1_15_t09_mock_provider_refused_in_staging_and_production(
    env: pytest.MonkeyPatch, sbam_env: str
) -> None:
    env.setenv("SBAM_ENV", sbam_env)
    env.setenv("LLM_PROVIDER", "mock")
    with pytest.raises(SettingsError, match="LLM_PROVIDER=mock is forbidden"):
        load_settings()


def test_e1_15_t09_unset_provider_counts_as_mock_so_production_fails_closed(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("SBAM_ENV", "production")
    env.delenv("LLM_PROVIDER", raising=False)
    with pytest.raises(SettingsError, match="forbidden"):
        load_settings()


@pytest.mark.parametrize(
    ("sbam_env", "provider"),
    [
        ("development", "mock"),
        ("ci", "mock"),
        ("production", "bifrost"),
        ("staging", "bifrost"),
        ("development", "openai"),  # #1082: OpenAI directly is a real provider
        ("production", "openai"),
    ],
)
def test_e1_15_t09_other_combinations_start(
    env: pytest.MonkeyPatch, sbam_env: str, provider: str
) -> None:
    env.setenv("SBAM_ENV", sbam_env)
    env.setenv("LLM_PROVIDER", provider)
    env.setenv("UPLOAD_TOKEN_KEY", "k" * 40)  # required once deployed (A-14)
    assert load_settings().llm_provider == provider


def test_e1_15_t09_unknown_provider_is_rejected(env: pytest.MonkeyPatch) -> None:
    env.setenv("LLM_PROVIDER", "openrouter")
    with pytest.raises(SettingsError, match="LLM_PROVIDER"):
        load_settings()


# A-27: the mock runs only where SBAM_ENV is on the allowlist; every other spelling is deployed.
@pytest.mark.parametrize(
    "sbam_env",
    [" production", "production ", "prod-eu", "prd", "live", "stage", "staging-2", "uat", "local"],
)
def test_a27_t01_mock_provider_refused_for_every_non_dev_spelling(
    env: pytest.MonkeyPatch, sbam_env: str
) -> None:
    env.setenv("SBAM_ENV", sbam_env)
    env.setenv("LLM_PROVIDER", "mock")
    with pytest.raises(SettingsError, match="LLM_PROVIDER=mock is forbidden"):
        load_settings()


@pytest.mark.parametrize("sbam_env", ["development", "test", "ci", "CI", " Development "])
def test_a27_t02_mock_provider_runs_in_dev_spellings(
    env: pytest.MonkeyPatch, sbam_env: str
) -> None:
    env.setenv("SBAM_ENV", sbam_env)
    env.setenv("LLM_PROVIDER", "mock")
    assert load_settings().llm_provider == "mock"


def test_a27_t03_blank_sbam_env_is_not_a_dev_env(env: pytest.MonkeyPatch) -> None:
    env.setenv("SBAM_ENV", "   ")
    env.setenv("LLM_PROVIDER", "mock")
    with pytest.raises(SettingsError):
        load_settings()


# A-09: a template secret ("change-me-...") must not run in a deployed environment.
@pytest.mark.parametrize(
    "name",
    [
        "STORAGE_SIGNING_KEY",
        "KEYCLOAK_ADMIN_CLIENT_SECRET",
        "TUSD_HOOK_SECRET",
        "WORKSPACE_CONTEXT_KEY",  # AUTH-01: the public .env.example value must never sign in prod
    ],
)
@pytest.mark.parametrize("sbam_env", ["staging", "production", "prod-eu", " production"])
def test_a09_t01_placeholder_secret_refused_when_deployed(
    env: pytest.MonkeyPatch, name: str, sbam_env: str
) -> None:
    env.setenv("SBAM_ENV", sbam_env)
    env.setenv("LLM_PROVIDER", "bifrost")
    env.setenv(name, "Change-Me-secret-0000")  # any case
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert name in str(info.value) and "Change-Me" not in str(info.value)


def test_a09_t02_placeholder_secret_still_works_in_dev(env: pytest.MonkeyPatch) -> None:
    env.setenv("SBAM_ENV", "development")
    env.setenv("TUSD_HOOK_SECRET", "change-me-tusd")
    assert load_settings().tusd_hook_secret is not None


def test_a09_t03_real_secret_starts_when_deployed(env: pytest.MonkeyPatch) -> None:
    env.setenv("SBAM_ENV", "production")
    env.setenv("LLM_PROVIDER", "bifrost")
    env.setenv("TUSD_HOOK_SECRET", "9f2c" * 16)
    env.setenv("UPLOAD_TOKEN_KEY", "7b1e" * 16)
    assert load_settings().tusd_hook_secret is not None


# A-14: upload tokens are signed with their own key, not the tusd hook secret.
def _deployed(env: pytest.MonkeyPatch, **values: str) -> None:
    env.setenv("SBAM_ENV", "production")
    env.setenv("LLM_PROVIDER", "bifrost")
    env.setenv("TUSD_HOOK_SECRET", "hook-" + "a" * 40)
    for name, value in values.items():
        env.setenv(name.upper(), value)


def test_a14_t01_deployed_requires_its_own_upload_token_key(env: pytest.MonkeyPatch) -> None:
    _deployed(env)
    with pytest.raises(SettingsError, match="UPLOAD_TOKEN_KEY is required"):
        load_settings()


def test_a14_t02_deployed_refuses_the_hook_secret_reused_as_the_token_key(
    env: pytest.MonkeyPatch,
) -> None:
    _deployed(env, upload_token_key="hook-" + "a" * 40)
    with pytest.raises(SettingsError, match="must differ"):
        load_settings()


def test_a14_t03_the_two_secrets_are_independent_when_deployed(env: pytest.MonkeyPatch) -> None:
    _deployed(env, upload_token_key="token-" + "b" * 40)
    settings = load_settings()
    assert settings.upload_token_secret() == "token-" + "b" * 40
    assert settings.upload_token_secret() != settings.tusd_hook_secret.get_secret_value()  # type: ignore[union-attr]


# SF-13: a deployed environment cannot silently disable mandatory admin approval via config
# override.
def test_sf13_deployed_refuses_require_admin_approval_off(env: pytest.MonkeyPatch) -> None:
    _deployed(env, upload_token_key="token-" + "b" * 40, require_admin_approval="off")
    with pytest.raises(SettingsError, match="REQUIRE_ADMIN_APPROVAL=off is not allowed"):
        load_settings()


def test_sf13_deployed_auto_enforces_and_dev_off_is_the_only_exception(
    env: pytest.MonkeyPatch,
) -> None:
    from sbam_api.core.settings import admin_approval_required

    _deployed(env, upload_token_key="token-" + "b" * 40)  # default `auto`
    deployed = load_settings()
    assert deployed.require_admin_approval == "auto"
    assert admin_approval_required(deployed) is True  # deployed => enforced, not optional
    # `off` is a development-only compatibility exception
    env.setenv("SBAM_ENV", "development")
    env.setenv("REQUIRE_ADMIN_APPROVAL", "off")
    dev = load_settings()
    assert admin_approval_required(dev) is False


def test_a14_t04_dev_falls_back_to_the_hook_secret_and_prefers_its_own_key(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("SBAM_ENV", "development")
    env.setenv("TUSD_HOOK_SECRET", "hook-dev")
    assert load_settings().upload_token_secret() == "hook-dev"
    env.setenv("UPLOAD_TOKEN_KEY", "token-dev")
    assert load_settings().upload_token_secret() == "token-dev"
    env.delenv("TUSD_HOOK_SECRET")
    assert load_settings().upload_token_secret() == "token-dev"


def test_a14_t05_no_secret_at_all_means_uploads_off(env: pytest.MonkeyPatch) -> None:
    env.setenv("SBAM_ENV", "development")
    assert load_settings().upload_token_secret() is None


def test_a15_one_replica_may_use_a_per_process_cursor_key(env: pytest.MonkeyPatch) -> None:
    first, second = load_settings(), load_settings()
    assert first.sbam_api_replicas == 1
    assert first.cursor_secret.get_secret_value() != second.cursor_secret.get_secret_value()


@pytest.mark.parametrize("blank", [None, "", "  "])
def test_a15_several_replicas_need_a_shared_cursor_secret(
    env: pytest.MonkeyPatch, blank: str | None
) -> None:
    env.setenv("SBAM_API_REPLICAS", "2")
    if blank is not None:
        env.setenv("CURSOR_SECRET", blank)  # Compose passes an unset variable as ""
    with pytest.raises(SettingsError, match="CURSOR_SECRET"):
        load_settings()


def test_a15_several_replicas_with_a_secret_start(env: pytest.MonkeyPatch) -> None:
    env.setenv("SBAM_API_REPLICAS", "3")
    env.setenv("CURSOR_SECRET", "k" * 32)
    assert load_settings().cursor_secret.get_secret_value() == "k" * 32


def test_a15_a_blank_cursor_secret_never_becomes_the_key(env: pytest.MonkeyPatch) -> None:
    env.setenv("CURSOR_SECRET", "")
    assert len(load_settings().cursor_secret.get_secret_value()) == 64  # the random per-process key


# --- #764 (ADR 0030): the keys that encrypt a project's stored secrets ---------------------------

KEY_ONE = base64.b64encode(os.urandom(32)).decode()
KEY_TWO = base64.b64encode(os.urandom(32)).decode()
DEV_KEY = base64.b64encode(b"change-me-dev-only-secrets-key!!").decode()  # == compose/.env.example


def keyed(env: pytest.MonkeyPatch, spec: str | None, sbam_env: str) -> None:
    env.setenv("SBAM_ENV", sbam_env)
    if spec is None:
        env.delenv("SECRETS_KEYS", raising=False)
    else:
        env.setenv("SECRETS_KEYS", spec)
    if sbam_env not in ("development", "test", "ci"):
        env.setenv("LLM_PROVIDER", "bifrost")
        env.setenv("UPLOAD_TOKEN_KEY", "u" * 40)


def test_wg16_development_runs_without_keys_and_with_the_development_key(
    env: pytest.MonkeyPatch,
) -> None:
    keyed(env, None, "development")
    assert load_settings().secrets_keys is None
    keyed(env, f"*dev1:{DEV_KEY}", "development")
    assert load_settings().secrets_keys is not None


@pytest.mark.parametrize("sbam_env", ["production", "staging", "prod", "live"])
def test_wg16_a_deployed_environment_needs_the_keys(env: pytest.MonkeyPatch, sbam_env: str) -> None:
    keyed(env, None, sbam_env)
    with pytest.raises(SettingsError, match="SECRETS_KEYS is required"):
        load_settings()
    keyed(env, f"*k1:{KEY_ONE}", sbam_env)
    assert load_settings().secrets_keys is not None


@pytest.mark.parametrize(
    ("spec", "needle"),
    [
        (f"k1:{KEY_ONE}", "exactly one key active"),
        (f"*k1:{KEY_ONE},*k2:{KEY_TWO}", "exactly one key active"),
        ("*k1:not-base64!!", "not valid base64"),
        (f"*k1:{base64.b64encode(b'short').decode()}", "not 32 bytes"),
        (f"*k1:{KEY_ONE},k1:{KEY_TWO}", "twice"),
        ("*k1", "not `id:base64key`"),
    ],
)
@pytest.mark.parametrize("sbam_env", ["development", "production"])
def test_wg16_malformed_keys_fail_fast_in_every_environment_without_echoing_them(
    env: pytest.MonkeyPatch, spec: str, needle: str, sbam_env: str
) -> None:
    keyed(env, spec, sbam_env)
    with pytest.raises(SettingsError) as caught:
        load_settings()
    assert needle in str(caught.value)
    assert KEY_ONE not in str(caught.value) and KEY_TWO not in str(caught.value)


def test_wg16_the_development_key_is_refused_outside_development(env: pytest.MonkeyPatch) -> None:
    keyed(env, f"*dev1:{DEV_KEY}", "production")
    with pytest.raises(SettingsError, match="development placeholder"):
        load_settings()


def test_wg16_the_keys_never_show_in_the_settings_repr(env: pytest.MonkeyPatch) -> None:
    keyed(env, f"*k1:{KEY_ONE}", "development")
    assert KEY_ONE not in repr(load_settings())


def test_wg16_the_env_example_key_is_the_development_key_and_the_compose_file_passes_it_on() -> (
    None
):
    from pathlib import Path

    repo = Path(__file__).resolve().parents[3]
    example = (repo / "compose" / ".env.example").read_text(encoding="utf-8")
    assert f"SECRETS_KEYS=*dev1:{DEV_KEY}" in example and "SECRETS_ACTIVE_KEY_ID" not in example
    compose = (repo / "compose" / "compose.yaml").read_text(encoding="utf-8")
    assert "SECRETS_KEYS: ${SECRETS_KEYS:-}" in compose and "SECRETS_ACTIVE_KEY_ID" not in compose


# --- DIG-5: a deployed API never hands browsers a localhost upload address ----------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:1080/files/",  # the compose default
        "http://127.0.0.1:1080/files/",
        "http://127.0.0.2/files/",  # all of 127.0.0.0/8 is this machine
        "http://[::1]:1080/files/",
        "http://0.0.0.0:1080/files/",
        "https://tusd.localhost/files/",
        "not a url",
    ],
)
def test_dig5_t10_deployed_api_refuses_a_local_upload_address(
    env: pytest.MonkeyPatch, url: str
) -> None:
    env.setenv("SBAM_ENV", "production")
    env.setenv("LLM_PROVIDER", "bifrost")
    env.setenv("TUSD_PUBLIC_URL", url)
    with pytest.raises(SettingsError, match="TUSD_PUBLIC_URL") as err:
        load_settings()
    assert url not in str(err.value) or url == "not a url"  # names the variable, not a host to copy


def test_dig5_t11_a_public_address_starts_and_development_keeps_localhost(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("SBAM_ENV", "production")
    env.setenv("LLM_PROVIDER", "bifrost")
    env.setenv("UPLOAD_TOKEN_KEY", "k" * 40)  # required once deployed (A-14)
    env.setenv("TUSD_PUBLIC_URL", "https://bam-test.example.com/files/")
    assert load_settings().tusd_public_url == "https://bam-test.example.com/files/"
    env.setenv("SBAM_ENV", "development")
    env.setenv("TUSD_PUBLIC_URL", "http://localhost:1080/files/")
    assert load_settings().tusd_public_url == "http://localhost:1080/files/"


# --- AUTH-01/HOST-01: tenant/workspace selection on by default everywhere --------------------


def test_auth01_workspace_selection_defaults_to_on(env: pytest.MonkeyPatch) -> None:
    """Owner decision 2026-12-16: every supported environment offers inline tenant selection
    unless an operator explicitly opts out; nothing needs to set WORKSPACE_SELECTION for it."""
    assert load_settings().workspace_selection == "on"


def test_auth01_workspace_selection_can_be_explicitly_turned_off(env: pytest.MonkeyPatch) -> None:
    env.setenv("WORKSPACE_SELECTION", "off")
    assert load_settings().workspace_selection == "off"


def test_auth01_workspace_selection_rejects_an_unknown_value(env: pytest.MonkeyPatch) -> None:
    env.setenv("WORKSPACE_SELECTION", "maybe")
    with pytest.raises(SettingsError, match="WORKSPACE_SELECTION"):
        load_settings()


def test_auth01_workspace_context_key_unset_by_default(env: pytest.MonkeyPatch) -> None:
    """Unset is still a valid boot state (main.default_auth / workspace_router fail the two
    workspace endpoints closed at request time; nothing here crashes the whole app)."""
    assert load_settings().workspace_context_key is None
