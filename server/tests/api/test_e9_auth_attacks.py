"""Chaos / red-team tests for ADR 0049 steps a-c (#1270). Defensive tests of our own system.

Attacks on the super-admin allow-list, its audit, role escalation and the SQL port. SQLite stands
in for Postgres (no Docker); a Postgres-privilege check (the runtime role cannot write the table)
is covered by the migration itself, not by these tests.

The platform routes exercised are the 2 that `super_admin()` actually guards today: `GET
/admin/smtp/status` and `POST /admin/filetypes/import` (sent with no body/file here -- the gate
runs, and refuses, before FastAPI would validate a missing multipart file; confirmed directly).
There is no `/admin/tenants` any more (#1235): tenant lifecycle is CLI-only
(`identity/tenant_cli.py`), not an HTTP route, so it was dropped from this resurrection rather
than copied from the stale #1268 branch that still assumed it.
"""

import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from grants_fake import GrantOnly
from sbam_api.core.auth import PORTAL_ROLE_SET, ROLE_SUPER_ADMIN, effective_roles
from sbam_api.email.smtp_status import publish
from sbam_api.super_admin.grants import SqlSuperAdminGrants
from sbam_api.super_admin.models import SuperAdminGrant
from sbam_contracts.mail_status import MailConfigurationSnapshot
from test_auth import ADMIN_A, problem
from test_identity import ROOT, SUPER, Harness

API = Path(__file__).parents[2] / "api" / "sbam_api"
PLATFORM_ROUTES = [("GET", "/admin/smtp/status"), ("POST", "/admin/filetypes/import")]


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def use(h: Harness, grants: object) -> None:
    h.client.app.state.auth.super_admins = grants  # type: ignore[attr-defined]


def give_smtp_worker_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The route is the gate's demonstrative probe, not an SMTP test: give it a 200-shaped
    worker projection so these tests exercise the super-admin gate, not the unrelated
    worker-evidence fail-closed path added in 87c580b9."""
    path = tmp_path / "smtp-status.json"
    monkeypatch.setenv("SBAM_SMTP_STATUS_PATH", str(path))
    publish(
        path,
        MailConfigurationSnapshot(
            host_set=True, from_set=True, configured=True, observed_at=datetime.now(UTC)
        ),
    )


class Sub:
    """A token subject that is not a UUID (the realm cannot mint one; a forged claim could)."""

    def __init__(self, value: str) -> None:
        self.value = value

    def __str__(self) -> str:
        return self.value


def strip(body: dict[str, object]) -> dict[str, object]:
    return {k: v for k, v in body.items() if k != "correlation_id"}


# --- T41: the allow-list is exact, read per request, and fails closed ---


@pytest.mark.parametrize(
    "variant",
    [
        lambda s: s.upper(),
        lambda s: f" {s}",
        lambda s: f"{s} ",
        lambda s: f"{s}\n",
        lambda s: s.replace("-", ""),
        lambda s: s[:-1],
        lambda s: f"{s}0",
        lambda s: "%",
        lambda s: s[:8] + "%",
        lambda s: s.replace(s[0], "_", 1),
        lambda s: "",
    ],
)
def test_e9_t41_a_subject_that_only_resembles_a_grant_is_refused(
    h: Harness,
    variant: Callable[[str], str],
) -> None:
    use(h, GrantOnly({str(ROOT)}))
    token = h.realm.token(Sub(variant(str(ROOT))), **SUPER)  # type: ignore[arg-type]
    res = h.call("GET", "/admin/smtp/status", token)
    assert res.status_code in (401, 403), res.text


@pytest.mark.parametrize("variant", ["upper", "padded", "like", "nul", "long", "unicode"])
def test_e9_t41_the_sql_port_matches_exactly_and_never_raises(h: Harness, variant: str) -> None:
    with h.sessions() as s:
        SuperAdminGrant.metadata.create_all(
            s.get_bind(), tables=[SuperAdminGrant.metadata.tables["sbam.super_admin_grants"]]
        )
        s.add(SuperAdminGrant(keycloak_sub=str(ROOT), granted_by="test"))
        s.commit()
    grants = SqlSuperAdminGrants(lambda: h.sessions)
    probes = {
        "upper": str(ROOT).upper(),
        "padded": f" {ROOT} ",
        "like": "%",
        "nul": f"{ROOT}\x00x",
        "long": str(ROOT) * 50,
        "unicode": str(ROOT).replace("-", "\u2010"),
    }
    assert grants.is_granted(probes[variant]) is False
    assert grants.is_granted(str(ROOT)) is True  # the real one still works


def test_e9_t41_revoking_one_super_admin_leaves_the_others(
    h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    give_smtp_worker_evidence(tmp_path, monkeypatch)
    other = uuid.uuid4()
    grants = GrantOnly({str(ROOT), str(other)})
    use(h, grants)
    other_token = h.realm.token(other, **SUPER)
    assert h.call("GET", "/admin/smtp/status", other_token).status_code == 200
    grants.remove(str(ROOT))
    assert h.call("GET", "/admin/smtp/status", other_token).status_code == 200
    problem(h.call("GET", "/admin/smtp/status", h.root()), 403, "WRONG_PORTAL")


@pytest.mark.parametrize("method,path", PLATFORM_ROUTES)
def test_e9_t41_an_empty_list_denies_every_platform_route(
    h: Harness, method: str, path: str
) -> None:
    use(h, GrantOnly(set()))
    problem(h.call(method, path, h.root()), 403, "WRONG_PORTAL")


def test_e9_t41_the_role_must_come_from_realm_access_not_a_client_or_a_lookalike_claim(
    h: Harness,
) -> None:
    use(h, GrantOnly({str(ROOT)}))
    forged: list[dict[str, Any]] = [
        {"tenant_id": None, "realm_access": {"roles": ["Super-Admin"]}},
        {"tenant_id": None, "realm_access": {"roles": ["super-admin "]}},
        {"tenant_id": None, "realm_access": {"roles": []}, "roles": ["super-admin"]},
        {"tenant_id": None, "realm_access": {"roles": []}, "groups": ["/super-admin"]},
        {
            "tenant_id": None,
            "realm_access": {"roles": []},
            "resource_access": {"sbam-admin-portal": {"roles": ["super-admin"]}},
        },
        {"tenant_id": None, "realm_access": {"roles": []}, "super_admin": True},
    ]
    for claims in forged:
        res = h.call("GET", "/admin/smtp/status", h.realm.token(ROOT, **claims))
        assert res.status_code == 403, (claims, res.text)


# --- T41b: every refusal is audited and looks the same ---


@pytest.mark.parametrize("method,path", PLATFORM_ROUTES)
def test_e9_t41b_each_platform_route_audits_both_refusals_with_one_body(
    h: Harness, method: str, path: str
) -> None:
    use(h, GrantOnly(set()))
    not_listed = h.call(method, path, h.root())
    admin = h.realm.token(ADMIN_A, realm_access={"roles": ["sbam-admin"]})
    no_role = h.call(method, path, admin)
    assert h.audit.denials == ["super_admin_not_granted", "super_admin_role_missing"]
    assert not_listed.status_code == no_role.status_code == 403
    assert strip(not_listed.json()) == strip(no_role.json())
    keep = {"content-type", "www-authenticate", "etag", "retry-after"}

    def pick(r: Any) -> dict[str, str]:
        return {k: v for k, v in r.headers.items() if k in keep}

    assert pick(not_listed) == pick(no_role)


def test_e9_t41b_a_denied_call_runs_nothing_behind_the_refusal(h: Harness) -> None:
    use(h, GrantOnly(set()))
    res = h.call("GET", "/admin/smtp/status", h.root())
    assert res.status_code == 403
    assert "configured" not in res.text  # the handler's own body never ran


# --- T44: no path from a tenant role to a super-admin ---


def test_e9_t44_the_database_never_adds_super_admin_to_a_token() -> None:
    token = frozenset({"sbam-admin"})
    granted = frozenset({"sbam-admin", ROLE_SUPER_ADMIN})
    assert ROLE_SUPER_ADMIN not in effective_roles(token, granted)
    assert PORTAL_ROLE_SET >= {ROLE_SUPER_ADMIN}


@pytest.mark.parametrize("roles", [["super-admin"], ["sbam-admin", "super-admin"], ["SUPER-ADMIN"]])
def test_e9_t44_invite_refuses_to_assign_super_admin(h: Harness, roles: list[str]) -> None:
    use(h, GrantOnly(set()))
    admin = h.realm.token(ADMIN_A, realm_access={"roles": ["sbam-admin"]})
    res = h.call(
        "POST", "/admin/users/invite", admin, json={"email": "new@example.test", "roles": roles}
    )
    assert res.status_code in (400, 422), res.text
    assert not [u for u in h.users() if u.email == "new@example.test"]


def test_e9_t44_patching_a_user_to_super_admin_is_refused(h: Harness) -> None:
    use(h, GrantOnly(set()))
    admin = h.realm.token(ADMIN_A, realm_access={"roles": ["sbam-admin"]})
    for user in h.users():
        res = h.call(
            "PATCH",
            f"/admin/users/{user.id}",
            admin,
            json={"roles": ["super-admin"]},
            headers={"if-match": '"1"'},
        )
        assert res.status_code in (400, 404, 412, 422, 428), res.text
    assert not [u for u in h.users() if "super-admin" in (u.portal_roles or [])]


def test_e9_t44_only_the_operator_cli_writes_the_grants_table() -> None:
    """Architecture guard: no API module may import a writer of `super_admin_grants`."""
    allowed = {"super_admin/admin.py", "super_admin/repository.py", "super_admin/models.py"}
    pattern = re.compile(
        r"add_grant|delete_grant|import .*\bSuperAdminGrant\b|insert\(SuperAdminGrant"
    )
    offenders = [
        str(p.relative_to(API))
        for p in API.rglob("*.py")
        if "migrations" not in p.parts
        and str(p.relative_to(API)) not in allowed
        and p.name != "grants.py"
        and pattern.search(p.read_text())
    ]
    assert offenders == []


def test_e9_t44_the_api_has_no_route_that_names_the_grants() -> None:
    routes = [
        str(p.relative_to(API))
        for p in API.rglob("router.py")
        if re.search(r"super[-_]admin[-_]?grant|/grants", p.read_text())
    ]
    assert routes == []
