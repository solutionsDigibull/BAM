"""Workspace selection through the real HTTP stack: one account, several tenants, BAM authority."""

import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sbam_api.core.auth import Auth, TokenVerifier
from sbam_api.core.auth_cache import AuthStateCache
from sbam_api.core.workspace import CONTEXT_HEADER, EXPECTED_HEADER, WorkspaceSigner
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.service import SqlUserDirectory
from sbam_api.identity.workspace_directory import SqlWorkspaceDirectory
from sbam_api.main import create_app
from sbam_api.projects.repository import SqlMemberships
from sbam_contracts.api import API_BASE
from sqlalchemy.orm import Session, sessionmaker
from test_a12_session_per_request import sqlite_engine
from test_auth import AUDIENCE, ISSUER, FakeJwks, Realm
from test_core_app import ALL_OK, make_settings
from test_identity import Audit

KEY = b"k" * 32
SUB = uuid.uuid4()
TENANT_X, TENANT_Y, TENANT_Z = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
USER_X, USER_Y = uuid.UUID(int=SUB.int), uuid.uuid4()  # the second membership has its own id
BOTH = {
    "realm_access": {"roles": ["sbam-admin", "sbam-fde"]},
    "tenant_id": [str(TENANT_X), str(TENANT_Y)],
}


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


class H:
    def __init__(self, tmp_path: Path, cache: AuthStateCache | None = None) -> None:
        self.realm = Realm()
        self.clock = Clock()
        self.sessions: sessionmaker[Session] = sessionmaker(sqlite_engine(), expire_on_commit=False)
        self.signer = WorkspaceSigner(KEY, 600, self.clock)
        audit = Audit()
        auth = Auth(
            TokenVerifier(ISSUER, AUDIENCE, FakeJwks(self.realm)),
            memberships=SqlMemberships(lambda: self.sessions),
            audit=audit,
            directory=SqlUserDirectory(lambda: self.sessions, audit),
            state_cache=cache or AuthStateCache(0),
            workspaces=SqlWorkspaceDirectory(lambda: self.sessions),
            workspace_signer=self.signer,
        )
        self.app = create_app(make_settings(tmp_path), ALL_OK, auth)
        self.app.state.sessions = self.sessions
        self.client = TestClient(self.app)
        with self.sessions() as s:
            for tid, name in ((TENANT_X, "Alpha"), (TENANT_Y, "Beta"), (TENANT_Z, "Gamma")):
                s.add(Tenant(id=tid, name=name))
            s.commit()
            self.member(s, TENANT_X, USER_X, ["sbam-admin"])
            self.member(s, TENANT_Y, USER_Y, ["sbam-fde"])
            s.commit()

    @staticmethod
    def member(s: Session, tenant: uuid.UUID, uid: uuid.UUID, roles: list[str], **kw: Any) -> None:
        s.add(
            User(
                id=uid,
                tenant_id=tenant,
                keycloak_sub=str(SUB),
                email="p@example.test",
                portal_roles=roles,
                status=kw.get("status", "ACTIVE"),
                row_version=1,
            )
        )

    def token(self, **overrides: Any) -> str:
        claims = {
            **BOTH,
            "sid": "s1",
            "acr": "1",
            "auth_time": int(time.time()),
            "email": "p@example.test",
            "email_verified": True,
            **overrides,
        }
        return self.realm.token(SUB, **claims)

    def get(self, path: str, token: str | None = None, **headers: str) -> Any:
        return self.client.get(
            f"{API_BASE}{path}",
            headers={"authorization": f"Bearer {token or self.token()}", **headers},
        )

    def select(self, tenant: uuid.UUID, token: str | None = None) -> Any:
        return self.client.post(
            f"{API_BASE}/workspaces/select",
            json={"tenant_id": str(tenant)},
            headers={"authorization": f"Bearer {token or self.token()}"},
        )


@pytest.fixture
def h(tmp_path: Path) -> Iterator[H]:
    yield H(tmp_path)


# --- the signed context ---------------------------------------------------------------------


def test_ws_signer_roundtrip_tamper_expiry_key_and_size() -> None:
    clock = Clock()
    signer = WorkspaceSigner(KEY, 60, clock)
    token = signer.mint(sid="s", subject="u", tenant_id=TENANT_X, user_id=USER_X)
    claim = signer.verify(token)
    assert claim is not None and claim.tenant_id == TENANT_X and claim.user_id == USER_X
    payload, mac = token.split(".")
    assert signer.verify(payload + "." + mac[:-2] + "AA") is None
    assert signer.verify("x" + payload[1:] + "." + mac) is None
    assert WorkspaceSigner(b"z" * 32, 60, clock).verify(token) is None
    assert signer.verify("a" * 5000) is None and signer.verify("") is None
    clock.now += 61
    assert signer.verify(token) is None
    with pytest.raises(ValueError):
        WorkspaceSigner(b"short")


def test_auth01_same_key_bytes_verify_across_independent_signer_instances() -> None:
    """Every app instance (several API replicas) and every process restart constructs its OWN
    `WorkspaceSigner` from the persisted `workspace_context_key` bytes; nothing is shared in
    memory. The only thing that must be shared is the key material itself: two independently
    constructed signers from the SAME bytes verify each other's tokens (one shared signing
    authority across instances/restarts), while a signer from different bytes never does, however
    many instances mint or verify."""
    clock = Clock()
    replica_1 = WorkspaceSigner(KEY, 600, clock)
    token = replica_1.mint(sid="s", subject="u", tenant_id=TENANT_X, user_id=USER_X)
    # a second instance from the identical key (another replica, or the same replica reborn after
    # a restart) verifies a token it never minted itself
    replica_2 = WorkspaceSigner(KEY, 600, Clock())
    claim = replica_2.verify(token)
    assert claim is not None and claim.tenant_id == TENANT_X and claim.user_id == USER_X
    # a third instance from DIFFERENT bytes (a misconfigured replica, or a rotated key) never does
    stranger = WorkspaceSigner(b"d" * 32, 600, Clock())
    assert stranger.verify(token) is None


# --- eligibility is BAM's, not the token's ---------------------------------------------------


def test_ws_list_uses_bam_rows_and_filters_roles_per_tenant(h: H) -> None:
    body = h.get("/workspaces").json()
    assert body["decision"] == "pick"
    by_name = {w["name"]: w["roles"] for w in body["workspaces"]}
    # the token holds BOTH portal roles, but each tenant grants only its own row's role
    assert by_name == {"Alpha": ["sbam-admin"], "Beta": ["sbam-fde"]}
    assert "user_id" not in str(body)


def test_ws_a_claimed_tenant_without_a_membership_is_not_offered_or_selectable(h: H) -> None:
    token = h.token(tenant_id=[str(TENANT_X), str(TENANT_Z)])
    names = {w["name"] for w in h.get("/workspaces", token).json()["workspaces"]}
    assert names == {"Alpha", "Beta"}  # Gamma is only in the token claim
    assert h.select(TENANT_Z, token).status_code == 404
    assert h.select(uuid.uuid4(), token).status_code == 404


def test_ws_zero_one_and_many(h: H) -> None:
    assert (
        h.get("/workspaces", h.token(realm_access={"roles": ["sbam-ops"]})).json()["decision"]
        == "deny"
    )
    with h.sessions() as s:
        s.query(User).filter(User.tenant_id == TENANT_Y).delete()
        s.commit()
    one = h.get("/workspaces").json()
    assert one["decision"] == "auto" and len(one["workspaces"]) == 1


def test_ws_inactive_tenant_deleted_or_deactivated_members_are_not_eligible(h: H) -> None:
    with h.sessions() as s:
        s.query(User).filter(User.tenant_id == TENANT_Y).update({"status": "DEACTIVATED"})
        s.commit()
    assert [w["name"] for w in h.get("/workspaces").json()["workspaces"]] == ["Alpha"]
    with h.sessions() as s:
        s.get(Tenant, TENANT_X).status = "SUSPENDED"  # type: ignore[union-attr]
        s.commit()
    assert h.get("/workspaces").json()["decision"] == "deny"


def test_ws_super_admin_never_selects_a_customer_workspace(h: H) -> None:
    token = h.token(realm_access={"roles": ["super-admin", "sbam-admin"]})
    assert h.get("/workspaces", token).status_code == 403
    assert h.select(TENANT_X, token).status_code == 403


# --- selecting, using and refusing a context -------------------------------------------------


def _ctx(h: H, tenant: uuid.UUID) -> str:
    response = h.select(tenant)
    assert response.status_code == 200, response.text
    return str(response.json()["context"])


def test_ws_selected_context_routes_the_request_to_that_tenant_user(h: H) -> None:
    x, y = _ctx(h, TENANT_X), _ctx(h, TENANT_Y)
    in_x = h.get("/me", **{CONTEXT_HEADER: x}).json()
    in_y = h.get("/me", **{CONTEXT_HEADER: y}).json()
    assert in_x["tenant"]["id"] == str(TENANT_X) and in_y["tenant"]["id"] == str(TENANT_Y)
    assert in_x["user"]["id"] == str(USER_X) and in_y["user"]["id"] == str(USER_Y)


def test_ws_roles_do_not_escalate_across_workspaces(h: H) -> None:
    x, y = _ctx(h, TENANT_X), _ctx(h, TENANT_Y)
    assert h.get("/admin/users", **{CONTEXT_HEADER: x}).status_code == 200
    # same token, same session, but in Beta the database grants only sbam-fde
    assert h.get("/admin/users", **{CONTEXT_HEADER: y}).status_code == 403


def test_ws_context_is_bound_to_session_subject_and_signature(h: H) -> None:
    ctx = _ctx(h, TENANT_X)
    other_session = h.token(sid="s2")
    assert h.get("/me", other_session, **{CONTEXT_HEADER: ctx}).status_code == 401
    assert h.get("/me", **{CONTEXT_HEADER: ctx[:-3] + "AAA"}).status_code == 401
    assert h.get("/me", **{CONTEXT_HEADER: "garbage"}).status_code == 401
    other_subject = h.realm.token(uuid.uuid4(), sid="s1", **BOTH)
    assert h.get("/me", other_subject, **{CONTEXT_HEADER: ctx}).status_code == 401


def test_ws_expired_context_is_refused_and_a_fresh_select_works(h: H) -> None:
    ctx = _ctx(h, TENANT_X)
    h.clock.now += 601
    assert h.get("/me", **{CONTEXT_HEADER: ctx}).status_code == 401
    h.clock.now -= 601
    assert h.get("/me", **{CONTEXT_HEADER: _ctx(h, TENANT_X)}).status_code == 200


def test_ws_stale_page_request_is_rejected_not_reinterpreted(h: H) -> None:
    y = _ctx(h, TENANT_Y)  # the user switched to Beta, a stale page still believes Alpha
    stale = h.get("/me", **{CONTEXT_HEADER: y, EXPECTED_HEADER: str(TENANT_X)})
    assert stale.status_code == 409
    assert h.get("/me", **{CONTEXT_HEADER: y, EXPECTED_HEADER: str(TENANT_Y)}).status_code == 200


def test_ws_membership_revoked_after_selection_ends_the_context_at_once(h: H) -> None:
    y = _ctx(h, TENANT_Y)
    assert h.get("/me", **{CONTEXT_HEADER: y}).status_code == 200
    with h.sessions() as s:
        s.query(User).filter(User.tenant_id == TENANT_Y).update({"status": "DEACTIVATED"})
        s.commit()
    assert h.get("/me", **{CONTEXT_HEADER: y}).status_code == 401
    with h.sessions() as s:
        s.query(User).filter(User.tenant_id == TENANT_Y).delete()
        s.commit()
    assert h.get("/me", **{CONTEXT_HEADER: y}).status_code == 401  # never re-created by a request
    with h.sessions() as s:
        assert s.query(User).filter(User.tenant_id == TENANT_Y).count() == 0


def test_ws_a_context_without_a_configured_signer_fails_closed_not_silently_off(h: H) -> None:
    """WORKSPACE_SELECTION defaults to `on` (make_settings uses the Settings default): a signer
    that goes missing (key lost, invalid, rotated out) must never be re-read as "feature
    disabled" (404). It answers 503, loudly, so an operator sees a misconfiguration, not a
    vanished feature."""
    ctx = _ctx(h, TENANT_X)
    assert h.app.state.settings.workspace_selection == "on"
    h.app.state.auth.workspace_signer = None
    assert h.get("/me", **{CONTEXT_HEADER: ctx}).status_code == 401
    assert h.select(TENANT_X).status_code == 503
    assert h.get("/workspaces").status_code == 503


def test_ws_signer_missing_with_selection_explicitly_off_is_a_plain_404(h: H) -> None:
    """A server that deliberately opts out (`workspace_selection=off`) still answers the old,
    honest "not configured here" 404: only the unexplained/misconfigured case fails closed."""
    h.app.state.auth.workspace_signer = None
    h.app.state.settings.workspace_selection = "off"
    assert h.select(TENANT_X).status_code == 404
    assert h.get("/workspaces").status_code == 404


def test_ws_privileged_switch_needs_a_recent_authentication(h: H) -> None:
    stale = h.token(auth_time=int(time.time()) - 3600)
    refused = h.select(TENANT_X, stale)  # Alpha grants sbam-admin
    assert refused.status_code == 401 and "max_age" in refused.headers["www-authenticate"]
    assert h.select(TENANT_Y, stale).status_code == 200  # a non-privileged workspace is fine
    assert h.select(TENANT_X, h.token(auth_time=int(time.time()) - 10)).status_code == 200


# --- cache isolation ------------------------------------------------------------------------


def test_ws_auth_state_cache_never_answers_for_another_workspace(tmp_path: Path) -> None:
    h = H(tmp_path, AuthStateCache(60))
    x, y = _ctx(h, TENANT_X), _ctx(h, TENANT_Y)
    assert h.get("/admin/users", **{CONTEXT_HEADER: x}).status_code == 200  # cached for Alpha
    assert h.get("/admin/users", **{CONTEXT_HEADER: y}).status_code == 403  # not Alpha's roles
    assert h.get("/admin/users", **{CONTEXT_HEADER: x}).status_code == 200
    cache = h.app.state.auth.state_cache
    assert cache.get(str(SUB), "s1", TENANT_X) is not None
    assert cache.get(str(SUB), "s1", TENANT_Y) is not None
    assert cache.get(str(SUB), "s1", TENANT_Z) is None and cache.get(str(SUB), "s1") is None
    cache.invalidate(str(SUB))  # one invalidation drops every workspace of the account
    assert cache.get(str(SUB), "s1", TENANT_X) is None


def test_ws_without_a_context_the_legacy_single_claim_path_is_unchanged(h: H) -> None:
    token = h.token(tenant_id=[str(TENANT_X)])
    assert h.get("/me", token).json()["tenant"]["id"] == str(TENANT_X)
    assert h.get("/me").json().get("tenant") in (None, {})  # two claims and no selection: no tenant


def test_ws_an_assurance_policy_fails_closed_when_the_realm_gives_no_acr(h: H) -> None:
    """Freshness is not assurance: with a required level, a fresh login without the signed `acr`
    (this realm emits none, ADR 0045) cannot enter a privileged workspace, and one with it can."""
    h.app.state.settings.workspace_privileged_acr = 2
    no_acr = h.token(acr=None, auth_time=int(time.time()) - 5)
    refused = h.select(TENANT_X, no_acr)
    assert refused.status_code == 401 and "acr_values" in refused.headers["www-authenticate"]
    assert h.select(TENANT_X, h.token(acr="1")).status_code == 401  # level 1 < required 2
    assert h.select(TENANT_X, h.token(acr="2")).status_code == 200
    assert h.select(TENANT_Y, no_acr).status_code == 200  # a non-privileged workspace is unaffected


def test_ws_an_invited_membership_is_not_selectable_and_overflow_is_refused_not_truncated(
    h: H,
) -> None:
    with h.sessions() as s:
        s.query(User).filter(User.tenant_id == TENANT_Y).update({"status": "INVITED"})
        s.commit()
    assert [w["name"] for w in h.get("/workspaces").json()["workspaces"]] == ["Alpha"]
    assert h.select(TENANT_Y).status_code == 404  # an invitation is activated elsewhere, not here

    def too_many(subject: str) -> list[Any]:
        raise OverflowError("too many workspaces")

    h.app.state.auth.workspaces.memberships = too_many  # the directory refuses 51+ memberships
    body = h.get("/workspaces").json()
    assert body["decision"] == "deny" and body["workspaces"] == []  # no hidden auto-selection
    assert h.select(TENANT_X).status_code == 404
