"""E15.3-T01 IDOR matrix: the OpenAPI decides what must be in rbac_matrix.yaml (#137).

test_rbac_matrix.py (E2.7) runs every route x role of rbac_matrix.yaml against the seeded
two-tenant world. This file does not run a second matrix; it holds that matrix to the IDOR rule
from the other side, starting from the app's generated OpenAPI:

* every /api/v1 operation with a path parameter is either tenant-scoped or named in `UNSCOPED`
  with its reason; a new route that is neither fails here;
* every tenant-scoped operation has a matrix entry whose request uses tenant A's seeded ids and
  whose cross-tenant column is `404 NOT_FOUND`:
      /api/v1/projects/{project_id}/...  fde_b (tenant B's FDE) -> 404
      /api/v1/admin/...                   admin_b (tenant B's admin) -> 404. "Its own rule": an
                                          FDE token there is 403 WRONG_PORTAL (E2.7-T05);
* the FDE denials leave an `access_denied` row in audit_log (the spec's "audit entries"), which
  the E2.7 runner does not check.
"""

# ruff: noqa: E402

import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from rbac_world import (
    _ALL_OK,
    AUDIENCE,
    HOOK_SECRET,
    ISSUER,
    SIGNING_KEY,
    World,
    inventory,
    load_matrix,
)
from sbam_api.audit.models import AuditLog
from sbam_api.audit.security import ACCESS_DENIED
from sbam_api.core.auth import CurrentUser
from sbam_api.core.settings import load_settings
from sbam_api.identity import approval_router
from sbam_api.identity.approval_otp import ApprovalKeyring
from sbam_api.main import create_app
from sqlalchemy import func, select
from sqlalchemy.orm import Session

API = "/api/v1"
FDE_SCOPE = f"{API}/projects/{{project_id}}"
ADMIN_SCOPE = f"{API}/admin/"
CROSS_TENANT_ROLE = {"fde": "fde_b", "admin": "admin_b"}

# Routes under /api/v1 that take a path parameter but are not tenant-scoped by it. Each needs a
# reason; rbac_matrix.yaml still holds every role's answer for them.
UNSCOPED: dict[tuple[str, str], str] = {
    # Signed download: the HMAC signature over (key, tenant, exp) is the credential, not the
    # bearer token (test_idor.py E2.7-T08: a tampered link is 403 whatever the token).
    ("GET", f"{API}/files/{{key}}"): "signed URL, authorised by its signature",
    # Signed document link (#895): the HMAC over (tenant, project, document, exp) is the
    # credential, and the document is re-checked, tenant and project scoped, on every download
    # (test_895_document_access_api.py: other tenant / project / tampering are 404 / 403).
    (
        "GET",
        f"{API}/document-access/{{document_id}}",
    ): "signed link, authorised by its signature",
    # A notification belongs to its recipient (filtered by user id), not to a tenant id in the
    # path; the matrix holds it to 404 for everyone else.
    ("POST", f"{API}/notifications/{{notification_id}}/read"): "user-scoped",
    # An approval intent belongs to the actor, session and mailbox that asked (ADR 0050). The lookup
    # is keyed by (tenant, actor, session, id) under a row lock, so another tenant's admin, another
    # session of the same admin and an unknown id are one concealed 404 that charges nothing. The
    # route demands fresh acr-2 assurance BEFORE the lookup (RFC 9470 step-up 401), so the
    # cross-tenant 404 is proven with acr-2 tokens in tests/api/test_account_approval_routes.py
    # (route09), not with the matrix's acr-less cross-tenant token.
    # Published JSON Schemas: static platform data, the same for every tenant.
    ("GET", f"{API}/schemas/isatvon/{{version}}"): "static platform schema",
    ("GET", f"{API}/schemas/manifest/{{name}}"): "static platform schema",
    # The platform operator's API (super-admin only); a tenant admin is 403 WRONG_PORTAL.
    # master_type is an enum (RULES, SKILLS, ...), not an id: list and create act on the
    # caller's own tenant. Cross-tenant entries are .../{master_type}/{entry_id}, scoped below.
    (
        "GET",
        f"{API}/admin/masters/{{master_type}}",
    ): "enum parameter, caller's own tenant",
    (
        "POST",
        f"{API}/admin/masters/{{master_type}}",
    ): "enum parameter, caller's own tenant",
    # key is an enum (employees, customers, assets, systems): one row per (tenant, key), the
    # caller's own tenant (#782). Their RBAC rows are in rbac_matrix.yaml.
    ("GET", f"{API}/admin/master-lists/{{key}}"): "enum parameter, caller's own tenant",
    ("PUT", f"{API}/admin/master-lists/{{key}}"): "enum parameter, caller's own tenant",
    # key is an enum (rbac_matrix, guardrails, guardrail_lists, costing_tables): one tenant-level
    # document per (tenant, key), the caller's own tenant (#1353). RBAC rows in rbac_matrix.yaml.
    ("GET", f"{API}/admin/rule-settings/{{key}}"): "enum parameter, caller's own tenant",
    ("PUT", f"{API}/admin/rule-settings/{{key}}"): "enum parameter, caller's own tenant",
}

# Placeholders (World.value) that name another tenant's or the caller's own data: a cross-tenant
# request built from them would not be an IDOR probe.
NOT_TENANT_A = (
    "@project_b",
    "@run_b",
    "@master_b",
    "@tenant_b",
    "@user_admin_b",
    "@user_fde_b",
)

MATRIX = load_matrix()


def _collection_app() -> FastAPI:
    """The app as `create_app` builds it, only to read its OpenAPI at collection time."""
    settings = load_settings(
        _env_file=None,
        database_url="postgresql://sbam@127.0.0.1:1/sbam",
        storage_root=Path(tempfile.mkdtemp(prefix="e15-3-openapi-")),
        temporal_host="127.0.0.1:1",
        keycloak_issuer=ISSUER,
        keycloak_audience=AUDIENCE,
        enable_ping=True,
        tusd_hook_secret=SecretStr(HOOK_SECRET),
        storage_signing_key=SecretStr(SIGNING_KEY),
    )
    return create_app(settings, _ALL_OK)


def parameterised(app: FastAPI) -> dict[str, tuple[str, str]]:
    """operationId -> (METHOD, path) of every /api/v1 operation with a path parameter."""
    return {
        op: (method, path)
        for op, (method, path) in inventory(app).items()
        if path.startswith(f"{API}/") and "{" in path
    }


def scope(method: str, path: str) -> str:
    if (method, path) in UNSCOPED:
        return "unscoped"
    if path == FDE_SCOPE or path.startswith(FDE_SCOPE + "/"):
        return "fde"
    if path.startswith(ADMIN_SCOPE):
        return "admin"
    return "unclassified"


PARAMETERISED = parameterised(_collection_app())
SCOPED = sorted(
    (op, m, p, scope(m, p))
    for op, (m, p) in PARAMETERISED.items()
    if scope(m, p) in CROSS_TENANT_ROLE
)
FDE_ROUTES = [(op, m, p) for op, m, p, s in SCOPED if s == "fde" and op in MATRIX]


# Documented step-up exemption (approved 262a6c ruling). The confirm route resolves fresh acr-2
# assurance BEFORE the object, so an acr-less cross-tenant probe can only see the uniform 401; the
# concealment 404 is proven by the explicit (b) cases (test_t01_confirm_assured_*). Keep this list
# to step-up-anchored routes only.
STEP_UP_EXEMPT = {"confirm_approval_api_v1_admin_account_approvals__approval_id__confirm_post"}


def matrix_problems(operation_id: str, kind: str) -> list[str]:
    """Why the matrix entry of a tenant-scoped route is not an IDOR probe ([] if it is)."""
    entry = MATRIX.get(operation_id)
    if entry is None:
        return [f"{operation_id}: tenant-scoped route has no entry in rbac_matrix.yaml"]
    problems = []
    role = CROSS_TENANT_ROLE[kind]
    expected = entry.raw_expect.get(role)
    if operation_id in STEP_UP_EXEMPT and expected == "401 UNAUTHENTICATED":
        # documented step-up exemption: the uniform 401 gate precedes the object (see
        # STEP_UP_EXEMPT)
        pass
    elif expected != "404 NOT_FOUND":
        problems.append(f"{operation_id}: {role} expects {expected!r}, not 404")
    values = [str(v) for v in entry.request.params.values()]
    foreign = [v for v in values if v in NOT_TENANT_A]
    if foreign:
        problems.append(f"{operation_id}: path uses {foreign}, not tenant A's ids")
    if kind == "fde" and entry.request.params.get("project_id") != "@project_a":
        problems.append(f"{operation_id}: project_id is not @project_a")
    return problems


# --- the inventory --------------------------------------------------------------------------


def test_e15_3_t01_inventory_is_not_empty() -> None:
    """Guards against a vacuous pass: every case below comes from this inventory."""
    assert len(PARAMETERISED) >= 50
    assert sum(1 for *_, s in SCOPED if s == "fde") >= 40
    assert sum(1 for *_, s in SCOPED if s == "admin") >= 5
    assert any(p.endswith("/sow/versions/{version}/approve") for _, _, p in FDE_ROUTES)


def test_e15_3_t01_every_parameterised_route_is_classified() -> None:
    """A new route with a path parameter is tenant-scoped or listed in UNSCOPED, with a reason."""
    unclassified = sorted(
        f"{m} {p} ({op})" for op, (m, p) in PARAMETERISED.items() if scope(m, p) == "unclassified"
    )
    assert unclassified == [], "classify these routes (tenant-scoped prefix or UNSCOPED)"


def test_e15_3_t01_unscoped_allowlist_has_no_stale_entries() -> None:
    served = set(PARAMETERISED.values())
    assert sorted(k for k in UNSCOPED if k not in served) == []


def test_e15_3_t01_classifier_flags_a_new_unscoped_route() -> None:
    """The classification guard can fail: a route outside every scope is reported."""
    app = _collection_app()

    @app.get(f"{API}/widgets/{{widget_id}}")
    def widget(widget_id: str) -> dict[str, str]:  # pragma: no cover - never called
        return {}

    found = parameterised(app)
    assert [(m, p) for m, p in found.values() if scope(m, p) == "unclassified"] == [
        ("GET", f"{API}/widgets/{{widget_id}}")
    ]


def test_e15_3_t01_matrix_check_flags_missing_and_weak_entries() -> None:
    """The per-route check can fail: no entry, a non-404 column, and foreign ids are reported."""
    op = "get_run_api_v1_projects__project_id__runs__run_id__get"
    assert matrix_problems("not_in_the_matrix", "fde") == [
        "not_in_the_matrix: tenant-scoped route has no entry in rbac_matrix.yaml"
    ]
    entry = MATRIX[op]
    weak = entry.__class__(
        op,
        entry.request.__class__("GET", entry.request.path, {"project_id": "@project_b"}),
        entry.expect,
        {**entry.raw_expect, "fde_b": "403 WRONG_PORTAL"},
    )
    MATRIX[op] = weak
    try:
        assert len(matrix_problems(op, "fde")) == 3
    finally:
        MATRIX[op] = entry


# --- every tenant-scoped route is an IDOR probe in rbac_matrix.yaml --------------------------


@pytest.mark.parametrize(
    ("operation_id", "kind"),
    [pytest.param(op, s, id=f"{m} {p}") for op, m, p, s in SCOPED],
)
def test_e15_3_t01_scoped_route_is_a_cross_tenant_404_in_the_matrix(
    operation_id: str, kind: str
) -> None:
    """test_rbac_matrix.py then sends that request as the other tenant and asserts the 404."""
    assert matrix_problems(operation_id, kind) == []


# --- the denial is audited ------------------------------------------------------------------


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    """One world for the module: every request below is denied, so none changes it."""
    w = World(tmp_path_factory.mktemp("e15-3-t01"))
    yield w
    w.client.close()


def denied_rows(world: World) -> int:
    with world.sessions() as s:
        return int(
            s.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action == ACCESS_DENIED,
                    AuditLog.actor_id == str(world.actors["fde_b"].id),
                    AuditLog.entity_id == str(world.project_a),
                )
            )
            or 0
        )


@pytest.mark.parametrize(
    ("operation_id", "method", "path"),
    [pytest.param(*r, id=f"{r[1]} {r[2]}") for r in FDE_ROUTES],
)
def test_e15_3_t01_cross_tenant_fde_denial_writes_an_audit_entry(
    world: World, operation_id: str, method: str, path: str
) -> None:
    before_effects = world.side_effects()
    before = denied_rows(world)

    res = world.send("fde_b", MATRIX[operation_id].request)

    assert res.status_code == 404, f"{method} {path}: {res.status_code} {res.text[:300]}"
    assert world.side_effects() == before_effects, "a denied request changed state"
    assert denied_rows(world) == before + 1, "no access_denied audit entry for tenant A's id"


# --- confirm route: the two layers, explicit (reverted from UNSCOPED; reference: live probe 262a6c)
# -----
# (a) insufficient assurance -> ONE uniform 401, object-independent; (b) assured but unauthorized ->
# ONE
# concealed 404; plus a same-tenant control (a real object, wrong code) that is NOT 404.
import time
import uuid

CONFIRM_ROUTE = "/admin/account-approvals/{}/confirm"
APPROVAL_KEY = "idem-key-0001"
APPROVAL_KEYS = ApprovalKeyring({1: b"\x01" * 32}, active=1)


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    from sbam_api.identity.approval_models import AccountApproval
    from sbam_api.identity.provisioning_models import ProvisioningOperation

    for table in (AccountApproval.__table__, ProvisioningOperation.__table__):
        table.create(world.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]
    world.app.state.approval_keyring = APPROVAL_KEYS
    world.app.state.joined_commands = object()
    yield world
    world.client.close()


@pytest.fixture
def fake_joined(monkeypatch: pytest.MonkeyPatch, w: World) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def run(
        runtime: object,
        user: CurrentUser,
        fn: Callable[[Session], Any],
        *,
        command: str,
        payload: Any,
        key: str | None,
        **kwargs: Any,
    ) -> Any:
        calls.append({"command": command, "payload": payload, "key": key, "user": user})
        with w.sessions() as session:
            value = fn(session)
            session.commit()
            return value

    monkeypatch.setattr(approval_router, "run_joined", run)
    return calls


def _fresh_caller(world: World, *, acr: str = "2") -> str:
    return world.realm.token(
        world.actors["admin_a"].id,
        ["sbam-admin"],
        world.tenant_a,
        acr=acr,
        auth_time=int(time.time()),
        email="admin@example.test",
        email_verified=True,
        sid="sid-1",
    )


def _other_admin(world: World, *, acr: str) -> str:
    return world.realm.token(
        world.actors["admin_b"].id,
        ["sbam-admin"],
        world.tenant_b,
        acr=acr,
        auth_time=int(time.time()),
        email="b@example.test",
        email_verified=True,
        sid="sid-b",
    )


def _real_intent(world: World) -> str:
    issued = world.call(
        "POST",
        "/admin/account-approvals",
        "admin_a",
        token=_fresh_caller(world),
        headers={"idempotency-key": APPROVAL_KEY},
        json={"purpose": "CREATE", "target_email": "new.admin@example.test"},
    )
    assert issued.status_code == 201, issued.text
    return str(issued.json()["approval_id"])


def _confirm(world: World, token: str, approval_id: str) -> Any:
    return world.call(
        "POST",
        CONFIRM_ROUTE.format(approval_id),
        "admin_a",
        token=token,
        json={"code": "000000"},
    )


def _run_real(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    """The real service behind the route (as route09 does)."""
    from sbam_api.identity import approval_router

    def run(
        runtime: object,
        user: CurrentUser,
        fn: Callable[[Session], Any],
        **kwargs: Any,
    ) -> Any:
        with world.sessions() as session:
            value = fn(session)
            session.commit()
            return value

    monkeypatch.setattr(approval_router, "run_joined", run)
    monkeypatch.setattr(approval_router, "code_sender", lambda *a, **k: lambda *x: None)


def _body(res: Any) -> dict[str, Any]:
    return {k: v for k, v in res.json().items() if k != "correlation_id"}


@pytest.mark.parametrize("target", ["same_tenant_existing", "nonexistent", "cross_tenant_existing"])
def test_t01_confirm_insufficient_assurance_is_one_uniform_401(
    w: World, fake_joined: list[dict[str, Any]], target: str
) -> None:
    approval = str(uuid.uuid4()) if target == "nonexistent" else _real_intent(w)
    caller = (
        _other_admin(w, acr="1") if target == "cross_tenant_existing" else _fresh_caller(w, acr="1")
    )
    res = _confirm(w, caller, approval)
    assert res.status_code == 401, res.text
    assert "insufficient_user_authentication" in res.headers["www-authenticate"]
    assert not any(
        c["command"] == "account_approval_confirm" for c in fake_joined
    )  # no confirm command opened


def test_t01_confirm_insufficient_assurance_body_does_not_depend_on_the_object(
    w: World, fake_joined: list[dict[str, Any]]
) -> None:
    cases = [
        (_real_intent(w), _fresh_caller(w, acr="1")),
        (str(uuid.uuid4()), _fresh_caller(w, acr="1")),
        (_real_intent(w), _other_admin(w, acr="1")),
    ]
    bodies = []
    for approval, caller in cases:
        res = _confirm(w, caller, approval)
        assert res.status_code == 401, res.text
        bodies.append(_body(res))
    assert bodies[0] == bodies[1] == bodies[2], bodies


@pytest.mark.parametrize("target", ["cross_tenant_existing", "nonexistent"])
def test_t01_confirm_assured_unauthorized_is_one_uniform_concealed_404(
    w: World, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    _run_real(monkeypatch, w)
    approval = str(uuid.uuid4()) if target == "nonexistent" else _real_intent(w)
    res = _confirm(w, _other_admin(w, acr="2"), approval)
    assert res.status_code == 404, res.text
    assert res.json()["code"] == "NOT_FOUND"


def test_t01_confirm_assured_unauthorized_body_does_not_depend_on_the_object(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_real(monkeypatch, w)
    bodies = []
    for approval in (_real_intent(w), str(uuid.uuid4())):
        res = _confirm(w, _other_admin(w, acr="2"), approval)
        assert res.status_code == 404, res.text
        bodies.append(_body(res))
    assert bodies[0] == bodies[1], bodies


def test_t01_confirm_same_tenant_wrong_code_is_a_real_object_not_404(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_real(monkeypatch, w)
    approval = _real_intent(w)
    res = _confirm(w, _fresh_caller(w), approval)
    assert res.status_code != 404 and res.status_code < 500, res.text
