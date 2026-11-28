"""ADR 0049 step d: every route guarded by `super_admin()` is on the browser proxy's deny list.

The list is `client/src/lib/super-admin-routes.json`, read by the TypeScript proxy and by this
test, so a super-admin route added later without a deny entry fails here instead of becoming
reachable from a signed-in browser session."""

import json
from pathlib import Path

from fastapi.routing import APIRoute
from sbam_api.core.auth import super_admin
from sbam_api.main import discover_routers

DENY = Path(__file__).resolve().parents[3] / "client/src/lib/super-admin-routes.json"


def depends_on_super_admin(dependant: object) -> bool:
    return any(
        d.call is super_admin or depends_on_super_admin(d)
        for d in dependant.dependencies  # type: ignore[attr-defined]
    )


def super_admin_routes() -> set[str]:
    return {
        route.path
        for router in discover_routers()
        for route in router.routes
        if isinstance(route, APIRoute) and depends_on_super_admin(route.dependant)
    }


def test_adr0049_t11_every_super_admin_route_is_on_the_proxy_deny_list() -> None:
    listed = set(json.loads(DENY.read_text())["routes"])
    guarded = super_admin_routes()
    assert guarded, "no super_admin route found: the walk is broken"
    assert guarded <= listed, f"super_admin routes missing from the deny list: {guarded - listed}"


def test_adr0049_t12_the_deny_list_names_no_route_that_does_not_exist() -> None:
    listed = set(json.loads(DENY.read_text())["routes"])
    assert listed <= super_admin_routes(), "a deny entry matches no super_admin route (stale?)"
