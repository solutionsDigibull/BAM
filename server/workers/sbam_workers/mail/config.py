"""SMTP settings from `SBAM_SMTP_*` (ADR 0048), validated before anything connects.

The variables are the ones Keycloak's mail server already reads (`compose/.env.example`), plus three
for the worker. Nothing here is provider specific.

    SBAM_SMTP_HOST            empty: no mail server (`load_smtp_config` returns None)
    SBAM_SMTP_PORT            default 587 (465 when the security is `tls`)
    SBAM_SMTP_FROM            the sender address, required with a host
    SBAM_SMTP_FROM_NAME       display name, default `SBAM`
    SBAM_SMTP_USER / _PASSWORD  both or neither
    SBAM_SMTP_SECURITY        `none`, `starttls` or `tls`. Unset: `tls` when SBAM_SMTP_SSL is true,
                              else `starttls` unless SBAM_SMTP_STARTTLS is false
    SBAM_SMTP_RELAY           `true` declares an unauthenticated relay on purpose
    SBAM_SMTP_TIMEOUT_SECONDS default 30

In a deployed environment (`SBAM_ENV` not development/test/ci) the settings must be safe: the
connection is encrypted (`starttls` or `tls`), the host is not a development mail catcher or the
machine itself, and the server is authenticated unless the operator declared a relay. A violation
raises `SmtpConfigError`, which names the variables and never their values.
"""

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

Security = Literal["none", "starttls", "tls"]
SECURITIES: Final = ("none", "starttls", "tls")
DEFAULT_PORT: Final = 587
IMPLICIT_TLS_PORT: Final = 465
DEFAULT_TIMEOUT: Final = 30.0
# Names that are a development mail catcher or the machine itself: never a deployed mail server.
DEV_HOSTS: Final = frozenset(
    {"localhost", "mailpit", "mailhog", "maildev", "mailcatcher", "host.docker.internal"}
)
DEV_SUFFIXES: Final = (".localhost", ".local", ".internal")
HOST: Final = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
TRUE: Final = frozenset({"1", "true", "yes", "on"})
FALSE: Final = frozenset({"0", "false", "no", "off"})


class SmtpConfigError(ValueError):
    """The SMTP settings are missing or unsafe. Names the variables, never their values."""


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    sender: str
    sender_name: str
    security: Security
    user: str | None = None
    password: str | None = field(default=None, repr=False)  # never printed or logged
    relay: bool = False
    timeout_seconds: float = DEFAULT_TIMEOUT

    @property
    def authenticated(self) -> bool:
        return self.user is not None


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    """A true/false variable; unset or empty is `default`, anything else is an error."""
    value = env.get(name, "").strip().lower()
    if not value:
        return default
    if value in TRUE:
        return True
    if value in FALSE:
        return False
    raise SmtpConfigError(f"{name} must be true or false")


def is_dev_host(host: str) -> bool:
    """A development mail catcher or the machine itself (loopback, `localhost`, `*.local`)."""
    name = host.strip().lower().strip("[]")
    if name in DEV_HOSTS or name.endswith(DEV_SUFFIXES):
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified or address.is_link_local


def _security(env: Mapping[str, str]) -> Security:
    raw = env.get("SBAM_SMTP_SECURITY", "").strip().lower()
    if raw:
        if raw not in SECURITIES:
            raise SmtpConfigError("SBAM_SMTP_SECURITY must be none, starttls or tls")
        return raw  # type: ignore[return-value]
    ssl = _flag(env, "SBAM_SMTP_SSL", False)
    starttls_set = bool(env.get("SBAM_SMTP_STARTTLS", "").strip())
    starttls = _flag(env, "SBAM_SMTP_STARTTLS", True)
    if ssl and starttls and starttls_set:
        raise SmtpConfigError("SBAM_SMTP_SSL and SBAM_SMTP_STARTTLS are both true: choose one")
    if ssl:
        return "tls"
    return "starttls" if starttls else "none"


def _header_text(value: str, name: str) -> str:
    if any(ch in value for ch in "\r\n\0"):
        raise SmtpConfigError(f"{name} must be a single line")
    return value.strip()


def load_smtp_config(env: Mapping[str, str], *, deployed: bool) -> SmtpConfig | None:
    """The validated settings, or None when `SBAM_SMTP_HOST` is unset (no mail server)."""
    host = env.get("SBAM_SMTP_HOST", "").strip()
    if not host:
        return None
    if not HOST.fullmatch(host) and not is_dev_host(host):
        raise SmtpConfigError("SBAM_SMTP_HOST is not a host name or address")
    security = _security(env)
    raw_port = env.get("SBAM_SMTP_PORT", "").strip()
    try:
        port = int(raw_port) if raw_port else (IMPLICIT_TLS_PORT if security == "tls" else 587)
    except ValueError:
        raise SmtpConfigError("SBAM_SMTP_PORT must be a TCP port") from None
    if not 1 <= port <= 65535:
        raise SmtpConfigError("SBAM_SMTP_PORT must be a TCP port")
    sender = _header_text(env.get("SBAM_SMTP_FROM", ""), "SBAM_SMTP_FROM")
    if "@" not in sender or " " in sender or "<" in sender or ">" in sender:
        raise SmtpConfigError(
            "SBAM_SMTP_FROM must be the sender address when SBAM_SMTP_HOST is set"
        )
    name = _header_text(env.get("SBAM_SMTP_FROM_NAME", "SBAM"), "SBAM_SMTP_FROM_NAME") or "SBAM"
    user = env.get("SBAM_SMTP_USER", "").strip() or None
    password = env.get("SBAM_SMTP_PASSWORD") or None
    if (user is None) != (password is None):
        raise SmtpConfigError("SBAM_SMTP_USER and SBAM_SMTP_PASSWORD must be set together")
    relay = _flag(env, "SBAM_SMTP_RELAY", False)
    try:
        timeout = float(env.get("SBAM_SMTP_TIMEOUT_SECONDS", "").strip() or DEFAULT_TIMEOUT)
    except ValueError:
        raise SmtpConfigError("SBAM_SMTP_TIMEOUT_SECONDS must be a number") from None
    if not 0 < timeout <= 300:
        raise SmtpConfigError("SBAM_SMTP_TIMEOUT_SECONDS must be between 0 and 300")
    if deployed:
        if security == "none":
            raise SmtpConfigError("SBAM_SMTP_SECURITY=none is refused in a deployed environment")
        if is_dev_host(host):
            raise SmtpConfigError("SBAM_SMTP_HOST is a development host: refused when deployed")
        if user is None and not relay:
            raise SmtpConfigError(
                "SBAM_SMTP_USER and SBAM_SMTP_PASSWORD are required when deployed, "
                "unless SBAM_SMTP_RELAY=true declares an unauthenticated relay"
            )
    return SmtpConfig(host, port, sender, name, security, user, password, relay, timeout)
