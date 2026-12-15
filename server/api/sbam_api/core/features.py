"""Operations a deployment does not offer yet: explicitly unavailable, fail closed, at the API and
the
UI.

`DISABLED_FEATURES` (comma separated names from `FEATURES`) lists what this deployment does not
run, for example while Bifrost, CubeSandbox or OCR are not connected. A request for a disabled
operation is answered 503 `FEATURE_UNAVAILABLE` before it reaches any router, so nothing is
started, queued or written. An unknown name in the setting refuses startup (a typo must not
silently leave a feature on). Reads are never gated: only the operations that start work. Disabling
is security-neutral: it only removes capability, it never widens access. `GET /features` tells the
UI what to hide or disable.
"""

import re
from collections.abc import Iterable
from typing import Final

from starlette.types import ASGIApp, Receive, Scope, Send

from sbam_api.core.conventions import ApiError

# feature -> (method, path pattern under /api/v1) that START that work
FEATURES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "ingestion": (("POST", r"/projects/[^/]+/pipeline/start"),),
    "knowledge": (("POST", r"/projects/[^/]+/knowledge/rebuild"),),
    "sow": (
        ("POST", r"/projects/[^/]+/sow/regenerate"),
        ("POST", r"/projects/[^/]+/sow/versions"),
        ("POST", r"/projects/[^/]+/sow/new-version"),
    ),
    "breakdown": (
        ("POST", r"/projects/[^/]+/workflows/[^/]+/isatvon/validate"),
        ("POST", r"/projects/[^/]+/workflows/[^/]+/(?:generate|rebuild)"),
        ("POST", r"/projects/[^/]+/workflows/[^/]+/(?:macro|sub)-skills/[^/]+/regenerate"),
    ),
    "build": (
        ("POST", r"/projects/[^/]+/workflows/[^/]+/sub-skills/[^/]+/retry"),
        ("POST", r"/projects/[^/]+/workflows/[^/]+/sub-skills/[^/]+/held-patch/(?:accept|reject)"),
        ("POST", r"/projects/[^/]+/workflows/[^/]+/patch/generate"),
    ),
    "export": (("POST", r"/projects/[^/]+/workflows/[^/]+/versions/[^/]+/export"),),
}


def parse_disabled(raw: str | Iterable[str] | None) -> frozenset[str]:
    names = (
        [n.strip().lower() for n in raw.split(",")]
        if isinstance(raw, str)
        else [n.strip().lower() for n in (raw or ())]
    )
    wanted = frozenset(n for n in names if n)
    unknown = wanted - set(FEATURES)
    if unknown:
        raise ValueError(f"DISABLED_FEATURES names unknown features: {sorted(unknown)}")
    return wanted


class FeatureGateMiddleware:
    """Pure ASGI: no body is read, no session is opened, nothing is written for a refused
    request."""

    def __init__(self, app: ASGIApp, *, disabled: frozenset[str], base: str) -> None:
        self.app = app
        self.disabled = disabled
        self.rules = tuple(
            (feature, method, re.compile(re.escape(base) + pattern + r"/?$"))
            for feature in sorted(disabled)
            for method, pattern in FEATURES[feature]
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self.rules:
            method, path = scope["method"], scope["path"]
            for feature, m, pattern in self.rules:
                if method == m and pattern.match(path):
                    from sbam_api.core.errors import send_problem

                    await send_problem(
                        send,
                        ApiError(
                            503,
                            _code(),
                            "Not available",
                            f"{feature} is not available in this deployment yet",
                        ),
                    )
                    return
        await self.app(scope, receive, send)


def _code():  # type: ignore[no-untyped-def]
    from sbam_contracts.api import ErrorCode

    return ErrorCode.FEATURE_UNAVAILABLE
