"""BFF attestation of the app lease (FOLLOW-UP-BFF-ATTEST): HMAC over
lease/method/path/timestamp."""

import asyncio
from collections.abc import Callable
from typing import Any

from sbam_api.core.joined_mode import (
    AppLeaseMiddleware,
    app_lease_var,
    attestation_valid,
    sign_attestation,
)
from starlette.types import Receive, Scope, Send

KEY = b"k" * 32
LEASE = "11111111-1111-4111-8111-111111111111"
PATH = "/api/v1/admin/projects"


def _run(key: bytes | None, headers: list[tuple[bytes, bytes]]) -> str | None:
    seen: dict[str, str | None] = {}

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen["lease"] = app_lease_var.get()

    scope = {
        "type": "http",
        "method": "POST",
        "raw_path": PATH.encode(),
        "path": PATH,
        "headers": headers,
    }
    asyncio.run(AppLeaseMiddleware(app, attestation_key=key)(scope, None, None))
    return seen["lease"]


def _hdrs(ts: str, sig: str, lease: str = LEASE) -> list[tuple[bytes, bytes]]:
    return [
        (b"x-bam-app-lease", lease.encode()),
        (b"x-bam-app-lease-ts", ts.encode()),
        (b"x-bam-app-lease-sig", sig.encode()),
    ]


def test_valid_signature_accepted() -> None:
    import time

    ts = str(int(time.time()))
    assert _run(KEY, _hdrs(ts, sign_attestation(KEY, LEASE, "POST", PATH, ts))) == LEASE


def test_missing_wrong_stale_or_replayed_elsewhere_refused() -> None:
    import time

    ts = str(int(time.time()))
    good = sign_attestation(KEY, LEASE, "POST", PATH, ts)
    assert _run(KEY, [(b"x-bam-app-lease", LEASE.encode())]) is None  # no signature
    assert _run(KEY, _hdrs(ts, "0" * 64)) is None  # wrong signature
    assert (
        _run(KEY, _hdrs(ts, sign_attestation(b"x" * 32, LEASE, "POST", PATH, ts))) is None
    )  # other key
    assert _run(KEY, _hdrs(ts, good, "22222222-2222-4222-8222-222222222222")) is None  # other lease
    old = str(int(time.time()) - 120)
    assert _run(KEY, _hdrs(old, sign_attestation(KEY, LEASE, "POST", PATH, old))) is None  # stale
    assert not attestation_valid(KEY, LEASE, "GET", PATH, ts, good, time.time())  # other method


def test_no_key_keeps_binding_check_behaviour() -> None:
    assert _run(None, [(b"x-bam-app-lease", LEASE.encode())]) == LEASE
