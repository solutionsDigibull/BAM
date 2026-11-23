"""A-12c (#670): no route opens a session of its own through `Depends(session_factory)`.

A handler takes the request-scoped session (`core.request_session`), so the auth path, the guard and
the handler share one connection per request. Services that must keep a separate session (a row lock
held across a Temporal call) get the sessionmaker from `app_sessions(request.app.state)`.
"""

from pathlib import Path

API = Path(__file__).resolve().parents[2] / "api" / "sbam_api"


def test_a12c_t03_no_router_depends_on_session_factory() -> None:
    offenders = [
        str(p.relative_to(API))
        for p in sorted(API.rglob("*.py"))
        if "Depends(session_factory)" in p.read_text(encoding="utf-8")
    ]
    assert offenders == []
