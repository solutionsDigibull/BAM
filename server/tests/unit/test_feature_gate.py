"""Disabled features are refused 503 FEATURE_UNAVAILABLE before any router runs; reads stay open;
typos refuse startup."""

import asyncio

import pytest
from sbam_api.core.features import FEATURES, FeatureGateMiddleware, parse_disabled
from sbam_api.main import discover_routers
from sbam_contracts.api import API_BASE
from starlette.types import Message, Receive, Scope, Send


async def _call(app: FeatureGateMiddleware, method: str, path: str) -> tuple[int, bool]:
    sent: list[Message] = []
    reached = False

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal reached
        reached = True

    app.app = inner

    async def send(message: Message) -> None:
        sent.append(message)

    await app({"type": "http", "method": method, "path": path}, None, send)  # type: ignore[arg-type]
    status = next((m["status"] for m in sent if m["type"] == "http.response.start"), 0)
    return status, reached


def gate(*names: str) -> FeatureGateMiddleware:
    return FeatureGateMiddleware(None, disabled=parse_disabled(",".join(names)), base="/api/v1")  # type: ignore[arg-type]


P = "11111111-1111-1111-1111-111111111111"


def test_a_disabled_operation_is_refused_503_and_never_reaches_the_router() -> None:
    g = gate("export", "build")
    status, reached = asyncio.run(
        _call(g, "POST", f"/api/v1/projects/{P}/workflows/{P}/versions/v1/export")
    )
    assert (status, reached) == (503, False)
    status, reached = asyncio.run(
        _call(g, "POST", f"/api/v1/projects/{P}/workflows/{P}/sub-skills/{P}/retry")
    )
    assert (status, reached) == (503, False)


def test_reads_other_features_and_an_empty_setting_pass_through() -> None:
    g = gate("export")
    assert asyncio.run(_call(g, "GET", f"/api/v1/projects/{P}/workflows/{P}/versions/v1/export"))[1]
    assert asyncio.run(_call(g, "POST", f"/api/v1/projects/{P}/pipeline/start"))[1]
    assert asyncio.run(
        _call(gate(), "POST", f"/api/v1/projects/{P}/workflows/{P}/versions/v1/export")
    )[1]


def test_unknown_names_refuse_startup_and_every_feature_has_routes() -> None:
    with pytest.raises(ValueError, match="unknown"):
        parse_disabled("export,bifrost")
    assert all(routes for routes in FEATURES.values())


def test_every_gated_pattern_matches_a_real_route() -> None:
    """A pattern that matches no route would leave its feature silently enabled."""
    import re

    from fastapi.routing import APIRoute

    real = [
        (m, API_BASE + r.path)
        for rt in discover_routers()
        for r in rt.routes
        if isinstance(r, APIRoute)
        for m in (r.methods or ())
    ]
    for feature, rules in FEATURES.items():
        for method, pattern in rules:
            rx = re.compile(re.escape(API_BASE) + pattern + r"/?$")
            assert any(m == method and rx.match(re.sub(r"\{[^}]+\}", "abc", p)) for m, p in real), (
                feature,
                pattern,
            )
