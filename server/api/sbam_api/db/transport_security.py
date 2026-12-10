"""PostgreSQL transport security (audit R3): a deployed API and worker verify the server.

Credentials and tenant rows cross the container network, so a deployed environment must reach the
database over TLS with the server certificate AND hostname verified (`sslmode=verify-full` plus a
root certificate). `require` or `verify-ca` encrypt but let a network attacker present any
certificate, so they are refused. A Unix-socket URL never leaves the host and is exempt; SQLite
(unit tests) is not PostgreSQL. Nothing here ever returns or logs the URL, only the reason.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy.engine import make_url

TlsMode = Literal["auto", "required", "off"]


def tls_problem(database_url: str) -> str | None:
    """Why this URL does not meet the transport policy, or None when it does."""
    try:
        url = make_url(database_url)
    except Exception:  # a malformed URL is a refusal, never echoed
        return "DATABASE_URL is not a valid URL"
    if not url.drivername.startswith(("postgresql", "postgres")):
        return None
    host = url.host or str(url.query.get("host", ""))
    if not host or host.startswith("/"):  # Unix socket: never on the network
        return None
    mode = str(url.query.get("sslmode", ""))
    if mode != "verify-full":
        return (
            "DATABASE_URL must use sslmode=verify-full (server certificate and hostname "
            f"verified); found {mode or 'none'}"
        )
    if not url.query.get("sslrootcert"):
        return "DATABASE_URL needs sslrootcert=<CA file> so the server certificate can be verified"
    return None


def tls_required(mode: TlsMode, deployed: bool) -> bool:
    """`auto` follows the environment; `off` is only ever honoured outside a deployed one."""
    if mode == "required":
        return True
    if mode == "off":
        if deployed:
            raise ValueError("SBAM_DB_TLS=off is not allowed in a deployed environment")
        return False
    return deployed
