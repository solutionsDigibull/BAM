"""E-SMTP.4: SBAM_SMTP_* validation. Stricter when deployed; no value ever reaches an error."""

import pytest
from sbam_workers.mail.config import SmtpConfig, SmtpConfigError, is_dev_host, load_smtp_config

PASSWORD = "s3cret-pw"  # noqa: S105 - a test value
GOOD = {
    "SBAM_SMTP_HOST": "smtp.mail.example",
    "SBAM_SMTP_FROM": "no-reply@sbam.example",
    "SBAM_SMTP_USER": "mailer",
    "SBAM_SMTP_PASSWORD": PASSWORD,
}


def load(
    extra: dict[str, str] | None = None, *, deployed: bool = True, drop: tuple[str, ...] = ()
) -> SmtpConfig:
    env = {**GOOD, **(extra or {})}
    for key in drop:
        env.pop(key, None)
    cfg = load_smtp_config(env, deployed=deployed)
    assert cfg is not None
    return cfg


def test_esmtp4_no_host_means_no_mail_server() -> None:
    assert load_smtp_config({}, deployed=True) is None
    assert load_smtp_config({"SBAM_SMTP_HOST": "  "}, deployed=False) is None


def test_esmtp4_a_safe_deployed_config_loads() -> None:
    cfg = load()
    assert isinstance(cfg, SmtpConfig)
    assert (cfg.host, cfg.port, cfg.security, cfg.authenticated) == (
        "smtp.mail.example",
        587,
        "starttls",
        True,
    )
    assert cfg.sender_name == "SBAM" and cfg.timeout_seconds == 30.0


def test_esmtp4_implicit_tls_defaults_to_port_465() -> None:
    cfg = load({"SBAM_SMTP_SECURITY": "tls"})
    assert (cfg.security, cfg.port) == ("tls", 465)
    assert load({"SBAM_SMTP_SSL": "true", "SBAM_SMTP_STARTTLS": ""}).security == "tls"
    assert load({"SBAM_SMTP_SECURITY": "tls", "SBAM_SMTP_PORT": "2465"}).port == 2465


@pytest.mark.parametrize("security", ["none", "NONE"])
def test_esmtp4_t24_deployed_refuses_security_none(security: str) -> None:
    with pytest.raises(SmtpConfigError, match="SBAM_SMTP_SECURITY=none"):
        load({"SBAM_SMTP_SECURITY": security})
    with pytest.raises(SmtpConfigError):
        load({"SBAM_SMTP_STARTTLS": "false", "SBAM_SMTP_SSL": "false"})  # derives to none


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "LOCALHOST",
        "127.0.0.1",
        "127.1.2.3",
        "::1",
        "[::1]",
        "0.0.0.0",  # noqa: S104
        "169.254.1.1",
        "mailpit",
        "mailhog",
        "host.docker.internal",
        "smtp.localhost",
        "relay.local",
    ],
)
def test_esmtp4_t24_deployed_refuses_a_development_host(host: str) -> None:
    assert is_dev_host(host)
    with pytest.raises(SmtpConfigError, match="development host"):
        load({"SBAM_SMTP_HOST": host})
    assert load({"SBAM_SMTP_HOST": host, "SBAM_SMTP_SECURITY": "none"}, deployed=False) is not None


def test_esmtp4_t24_deployed_needs_credentials_unless_a_relay_is_declared() -> None:
    no_auth = ("SBAM_SMTP_USER", "SBAM_SMTP_PASSWORD")
    with pytest.raises(SmtpConfigError, match="SBAM_SMTP_RELAY"):
        load(drop=no_auth)
    relay = load({"SBAM_SMTP_RELAY": "true"}, drop=no_auth)
    assert relay is not None and relay.relay and not relay.authenticated
    assert load({"SBAM_SMTP_RELAY": "false"}) is not None  # declared off, but credentials are set


def test_esmtp4_a_declared_relay_still_needs_encryption() -> None:
    with pytest.raises(SmtpConfigError, match="SBAM_SMTP_SECURITY=none"):
        load(
            {"SBAM_SMTP_RELAY": "true", "SBAM_SMTP_SECURITY": "none"},
            drop=("SBAM_SMTP_USER", "SBAM_SMTP_PASSWORD"),
        )


def test_esmtp4_development_accepts_mailpit_style_settings() -> None:
    cfg = load_smtp_config(
        {
            "SBAM_SMTP_HOST": "mailpit",
            "SBAM_SMTP_PORT": "1025",
            "SBAM_SMTP_FROM": "dev@sbam.test",
            "SBAM_SMTP_STARTTLS": "false",
        },
        deployed=False,
    )
    assert cfg is not None and (cfg.security, cfg.port, cfg.authenticated) == ("none", 1025, False)


@pytest.mark.parametrize(
    ("extra", "drop", "variable"),
    [
        ({"SBAM_SMTP_PORT": "abc"}, (), "SBAM_SMTP_PORT"),
        ({"SBAM_SMTP_PORT": "0"}, (), "SBAM_SMTP_PORT"),
        ({"SBAM_SMTP_PORT": "70000"}, (), "SBAM_SMTP_PORT"),
        ({"SBAM_SMTP_SECURITY": "ssl"}, (), "SBAM_SMTP_SECURITY"),
        ({"SBAM_SMTP_SSL": "true", "SBAM_SMTP_STARTTLS": "true"}, (), "SBAM_SMTP_SSL"),
        ({"SBAM_SMTP_SSL": "maybe"}, (), "SBAM_SMTP_SSL"),
        ({}, ("SBAM_SMTP_FROM",), "SBAM_SMTP_FROM"),
        ({"SBAM_SMTP_FROM": "not-an-address"}, (), "SBAM_SMTP_FROM"),
        ({"SBAM_SMTP_FROM": "a@b.example\r\nBcc: x@y.example"}, (), "SBAM_SMTP_FROM"),
        ({"SBAM_SMTP_FROM_NAME": "SBAM\nBcc: x@y"}, (), "SBAM_SMTP_FROM_NAME"),
        ({}, ("SBAM_SMTP_PASSWORD",), "SBAM_SMTP_USER"),
        ({}, ("SBAM_SMTP_USER",), "SBAM_SMTP_USER"),
        ({"SBAM_SMTP_HOST": "bad host!"}, (), "SBAM_SMTP_HOST"),
        ({"SBAM_SMTP_HOST": "smtp.example.com/evil"}, (), "SBAM_SMTP_HOST"),
        ({"SBAM_SMTP_TIMEOUT_SECONDS": "0"}, (), "SBAM_SMTP_TIMEOUT_SECONDS"),
        ({"SBAM_SMTP_TIMEOUT_SECONDS": "x"}, (), "SBAM_SMTP_TIMEOUT_SECONDS"),
    ],
)
def test_esmtp4_a_bad_setting_names_its_variable(
    extra: dict[str, str], drop: tuple[str, ...], variable: str
) -> None:
    for deployed in (True, False):
        with pytest.raises(SmtpConfigError, match=variable):
            load(extra, deployed=deployed, drop=drop)


def test_esmtp4_t06b_the_password_never_appears_in_repr_str_or_an_error() -> None:
    cfg = load()
    assert cfg is not None and cfg.password == PASSWORD
    assert PASSWORD not in repr(cfg) and PASSWORD not in str(cfg)
    for extra in (
        {"SBAM_SMTP_SECURITY": "none"},
        {"SBAM_SMTP_HOST": "localhost"},
        {"SBAM_SMTP_PORT": "x"},
    ):
        with pytest.raises(SmtpConfigError) as caught:
            load(extra)
        assert PASSWORD not in str(caught.value)
        assert "mailer" not in str(caught.value)
