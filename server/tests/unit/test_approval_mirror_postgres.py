# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""The APPROVAL branch of the provisioning routines (ADR 0050, approval-executor contract), as a tenant JOB login on real
PostgreSQL. The only role it can grant is the literal `sbam-admin`; the confirmed approval is the single source of truth,
re-read on EVERY call; the initiating admin must still be an ACTIVE sbam-admin; nothing is adopted.
"""

import json
import uuid
from typing import Any, cast

import psycopg
import pytest
from sbam_api.identity.approval_invitation import invitation_id_for
from test_central_authority_postgres import UA, A, B, World, w
from test_provisioning_mirror_postgres import CALL, Op, jw

pytest_plugins = ("test_project_tenant_root_postgres",)
SQL_ID = "md5('approval-invitation:' || %s::text)::uuid"


class Ap:
    """One confirmed approval + its operation (leased) for `purpose` CREATE or PROMOTE."""

    def __init__(self, w: World, purpose: str = "CREATE", role: str = "sbam-admin") -> None:
        self.w, self.owner, self.fence, self.purpose = w, uuid.uuid4(), 1, purpose
        self.admin, self.subject, self.approval, self.id, self.target = (
            uuid.uuid4() for _ in range(5)
        )
        self.email = f"adm-{self.id.hex[:8]}@example.test"
        self.snap: dict[str, Any] = {
            "purpose": purpose,
            "target_email": self.email,
            "target_role": role,
            "tenant_id": str(A),
            "target_user_id": str(self.target) if purpose == "PROMOTE" else None,
            "project_ids": [],
        }
        with w.root() as c:
            c.execute(
                "UPDATE sbam.tenants SET keycloak_org_id=%s WHERE id=%s", (str(uuid.uuid4()), A)
            )
            c.execute(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,ARRAY['sbam-admin'],'ACTIVE',1)",
                (self.admin, A, str(self.admin), f"init-{self.id.hex[:8]}@example.test"),
            )
            if purpose == "PROMOTE":
                c.execute(
                    "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,ARRAY['sbam-fde'],'ACTIVE',1)",
                    (self.target, A, str(self.target), self.email),
                )
            c.execute(
                "INSERT INTO sbam.account_approvals(id,tenant_id,actor_id,actor_sub,session_id,approval_email,request_snapshot,code_digest,key_version,expires_at,state,attempts,idempotency_key,request_fingerprint,row_version) "
                "VALUES(%s,%s,%s,%s,'s',%s,%s::jsonb,%s,1,now()+interval '1 hour','CONSUMED',0,%s,%s,1)",
                (
                    self.approval,
                    A,
                    self.admin,
                    str(self.admin),
                    "i@example.test",
                    json.dumps(self.snap),
                    "0" * 64,
                    uuid.uuid4().hex,
                    "1" * 64,
                ),
            )
            c.execute(
                "INSERT INTO sbam.identity_provisioning_operations(id,tenant_id,source_kind,source_id,request_snapshot,ownership_marker,state,checkpoint,"
                "attempts,lease_fence,lease_owner,lease_until,created_by,row_version) VALUES(%s,%s,'APPROVAL',%s,%s::jsonb,%s,'PENDING','PENDING',1,1,%s,now()+interval '2 minutes',%s,1)",
                (
                    self.id,
                    A,
                    self.approval,
                    json.dumps(self.snap),
                    uuid.uuid4(),
                    self.owner,
                    str(self.admin),
                ),
            )

    def accept_invitation(self, **over: Any) -> None:
        with self.w.root() as c:
            c.execute(
                "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,accepted_at,created_by,row_version,resend_count) "
                "VALUES(%s,%s,%s,ARRAY['sbam-admin'],false,'ACCEPTED',%s,now()+interval '1 day',now(),%s,1,0)",
                (
                    invitation_id_for(self.approval),
                    A,
                    over.get("email", self.email),
                    uuid.uuid4().hex * 2,
                    str(self.admin),
                ),
            )

    def call(self, action: str, *, subject: Any = None) -> Any:
        with self.w.as_("a_job", autocommit=True) as c:
            row = c.execute(
                CALL,
                (
                    self.id,
                    action,
                    str(subject or (self.target if self.purpose == "PROMOTE" else self.id)),
                    self.owner,
                    self.fence,
                ),
            ).fetchone()
            assert row is not None
            return str(row[0])

    def set(self, sql: str, *args: Any) -> None:
        with self.w.root() as c:
            c.execute(sql, args)

    def roles(self, uid: Any) -> list[str]:
        with self.w.root() as c:
            row = c.execute("SELECT portal_roles FROM sbam.users WHERE id=%s", (uid,)).fetchone()
        assert row is not None
        return cast(list[str], row[0])

    def prepared(self, subject: Any) -> None:
        self.set(
            "UPDATE sbam.identity_provisioning_operations SET state='PREPARED',checkpoint='PREPARED',idp_subject=%s WHERE id=%s",
            str(subject),
            self.id,
        )

    def admins(self) -> int:
        with self.w.root() as c:
            row = c.execute(
                "SELECT count(*) FROM sbam.users WHERE tenant_id=%s AND 'sbam-admin' = ANY(portal_roles)",
                (A,),
            ).fetchone()
        assert row is not None
        return int(row[0])


def refuses(ap: Ap, action: str, **kw: Any) -> None:
    with pytest.raises(psycopg.errors.Error):
        ap.call(action, **kw)


def test_apr01_create_needs_the_targets_own_accepted_invitation(jw: World) -> None:
    ap = Ap(jw)
    before = ap.admins()
    refuses(ap, "CREATE_INVITED")  # no invitation accepted: not executed
    ap.accept_invitation()
    sub = ap.id
    assert ap.call("CREATE_INVITED", subject=sub) == "INVITED"
    assert ap.call("CREATE_INVITED", subject=sub) == "REPLAY"
    assert ap.roles(sub) == ["sbam-admin"] and ap.admins() == before + 1
    ap.set(
        "UPDATE sbam.identity_provisioning_operations SET state='PREPARED',checkpoint='PREPARED',idp_subject=%s WHERE id=%s",
        str(sub),
        ap.id,
    )
    assert (
        ap.call("ACTIVATE", subject=sub) == "ACTIVE"
        and ap.call("ACTIVATE", subject=sub) == "REPLAY"
    )
    assert ap.admins() == before + 1  # replay never grants a second time


def test_apr02_the_invitation_must_be_exactly_the_mailbox_proof(jw: World) -> None:
    for mutate in (
        "UPDATE sbam.invitations SET membership=true WHERE id=%s",
        "UPDATE sbam.invitations SET roles=ARRAY['sbam-fde'] WHERE id=%s",
        "UPDATE sbam.invitations SET email='other@example.test' WHERE id=%s",
        "UPDATE sbam.invitations SET created_by='someone-else' WHERE id=%s",
        "UPDATE sbam.invitations SET state='REVOKED' WHERE id=%s",
    ):
        ap = Ap(jw)
        ap.accept_invitation()
        ap.set(mutate, invitation_id_for(ap.approval))
        refuses(ap, "CREATE_INVITED", subject=ap.id)
        with jw.root() as c:
            assert (
                c.execute("SELECT count(*) FROM sbam.users WHERE id=%s", (ap.id,)).fetchone()[0]
                == 0
            )


def test_apr03_promote_adds_the_one_role_and_touches_nothing_else(jw: World) -> None:
    ap = Ap(jw, "PROMOTE")
    assert ap.call("VERIFY_PROMOTE") == "VERIFIED"
    assert ap.roles(ap.target) == ["sbam-fde"]  # verify is read-only
    refuses(ap, "PROMOTE")  # not before the operation is PREPARED
    ap.prepared(ap.target)
    assert ap.call("PROMOTE") == "PROMOTED"
    assert sorted(ap.roles(ap.target)) == ["sbam-admin", "sbam-fde"]
    assert ap.call("PROMOTE") == "REPLAY" and sorted(ap.roles(ap.target)) == [
        "sbam-admin",
        "sbam-fde",
    ]
    with jw.root() as c:
        row = c.execute(
            "SELECT email,status,keycloak_sub FROM sbam.users WHERE id=%s", (ap.target,)
        ).fetchone()
    assert row == (ap.email, "ACTIVE", str(ap.target))


def test_apr04_promote_does_not_adopt_a_row_it_does_not_own(jw: World) -> None:
    for mutate in (
        "UPDATE sbam.users SET email='someone-else@example.test' WHERE id=%s",
        "UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s",
        "UPDATE sbam.users SET deleted_at=now() WHERE id=%s",
        "UPDATE sbam.users SET keycloak_sub='x' WHERE id=%s",
    ):
        ap = Ap(jw, "PROMOTE")
        ap.prepared(ap.target)
        ap.set(mutate, ap.target)
        refuses(ap, "PROMOTE")
        assert "sbam-admin" not in ap.roles(ap.target)
    ap = Ap(jw, "PROMOTE")
    ap.prepared(ap.target)
    ap.set(
        "UPDATE sbam.users SET tenant_id=%s WHERE id=%s", B, ap.target
    )  # a foreign tenant's account
    refuses(ap, "PROMOTE")


def test_apr05_source_authority_is_rechecked_on_every_call(jw: World) -> None:
    for mutate in (
        "UPDATE sbam.account_approvals SET state='PENDING' WHERE id=%s",
        "UPDATE sbam.account_approvals SET state='EXPIRED' WHERE id=%s",
    ):
        ap = Ap(jw, "PROMOTE")
        ap.prepared(ap.target)
        ap.set(mutate, ap.approval)
        refuses(ap, "PROMOTE")
        assert "sbam-admin" not in ap.roles(ap.target)
    # the initiating admin lost the role / was deactivated / the tenant is no longer active
    for mutate, table in (
        ("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", "admin"),
        ("UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s", "admin"),
        ("UPDATE sbam.tenants SET status='SUSPENDED' WHERE id=%s", "tenant"),
        ("UPDATE sbam.tenants SET keycloak_org_id=NULL WHERE id=%s", "tenant"),
    ):
        ap = Ap(jw, "PROMOTE")
        ap.set(mutate, ap.admin if table == "admin" else A)
        refuses(ap, "VERIFY_PROMOTE")
        ap.prepared(ap.target)
        refuses(ap, "PROMOTE")
        assert "sbam-admin" not in ap.roles(ap.target)
        ap.set(
            "UPDATE sbam.tenants SET status='ACTIVE', keycloak_org_id=%s WHERE id=%s",
            str(uuid.uuid4()),
            A,
        )


def test_apr06_a_demoted_initiator_before_activation_deactivates_the_mirror(jw: World) -> None:
    ap = Ap(jw)
    ap.accept_invitation()
    assert ap.call("CREATE_INVITED", subject=ap.id) == "INVITED"
    ap.set(
        "UPDATE sbam.identity_provisioning_operations SET state='PREPARED',checkpoint='PREPARED',idp_subject=%s WHERE id=%s",
        str(ap.id),
        ap.id,
    )
    ap.set("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", ap.admin)
    refuses(ap, "ACTIVATE", subject=ap.id)  # no enable
    assert ap.call("DEACTIVATE_REFUSED", subject=ap.id) == "DEACTIVATED"
    with jw.root() as c:
        assert (
            c.execute("SELECT status FROM sbam.users WHERE id=%s", (ap.id,)).fetchone()[0]
            == "DEACTIVATED"
        )
    assert ap.call("DEACTIVATE_REFUSED", subject=ap.id) == "REPLAY"


def test_apr07_only_the_literal_sbam_admin_is_ever_granted(jw: World) -> None:
    for role in ("super-admin", "sbam-fde", "member", "sbam-admin "):
        ap = Ap(jw, "PROMOTE", role=role)
        refuses(ap, "VERIFY_PROMOTE")
        ap.prepared(ap.target)
        refuses(ap, "PROMOTE")
        assert "super-admin" not in ap.roles(ap.target) and "sbam-admin" not in ap.roles(ap.target)
    ap = Ap(jw, role="super-admin")
    ap.accept_invitation()
    refuses(ap, "CREATE_INVITED", subject=ap.id)
    with jw.root() as c:
        assert c.execute("SELECT count(*) FROM sbam.users WHERE id=%s", (ap.id,)).fetchone()[0] == 0


def test_apr08_actions_belong_to_the_purpose_and_the_source(jw: World) -> None:
    create = Ap(jw)
    create.accept_invitation()
    refuses(create, "PROMOTE", subject=create.id)
    refuses(create, "VERIFY_PROMOTE", subject=create.id)
    promote = Ap(jw, "PROMOTE")
    refuses(promote, "CREATE_INVITED")
    refuses(promote, "ACTIVATE")
    # an INVITATION (FDE) operation can never be promoted
    fde = Op(jw)
    for action in ("VERIFY_PROMOTE", "PROMOTE"):
        with pytest.raises(psycopg.errors.Error):
            fde.call(action)
    assert promote.roles(promote.target) == ["sbam-fde"]


def test_apr09_a_stale_lease_or_foreign_caller_changes_nothing(jw: World) -> None:
    ap = Ap(jw, "PROMOTE")
    ap.owner, good = uuid.uuid4(), ap.owner
    refuses(ap, "PROMOTE")
    ap.owner, ap.fence = good, 2
    refuses(ap, "PROMOTE")
    ap.fence = 1
    ap.set(
        "UPDATE sbam.identity_provisioning_operations SET lease_until=now()-interval '1 second' WHERE id=%s",
        ap.id,
    )
    refuses(ap, "PROMOTE")
    assert "sbam-admin" not in ap.roles(ap.target)


def test_apr10_the_routine_owners_exposure_is_exactly_the_reviewed_column_grants(jw: World) -> None:
    """Reviewer condition 5: the only new exposure is column-scoped SELECT on five `account_approvals` columns and a
    column-scoped UPDATE of `users.portal_roles` (with the columns the FDE branch already used)."""
    from sbam_api.db.auth_job_sql import OWNER

    def priv(kind: str, table: str, column: str | None, privilege: str) -> bool:
        with jw.root() as c:
            if column is None:
                return bool(
                    c.execute(
                        "SELECT has_table_privilege(%s,%s,%s)", (OWNER, table, privilege)
                    ).fetchone()[0]
                )
            return bool(
                c.execute(
                    "SELECT has_column_privilege(%s,%s,%s,%s)", (OWNER, table, column, privilege)
                ).fetchone()[0]
            )

    granted = {"id", "tenant_id", "state", "actor_id", "request_snapshot"}
    with jw.root() as c:
        columns = [
            r[0]
            for r in c.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema='sbam' AND table_name='account_approvals'"
            ).fetchall()
        ]
    assert (
        granted <= set(columns) and set(columns) - granted
    )  # there are columns that must stay unreadable
    for column in columns:
        assert priv("c", "sbam.account_approvals", column, "SELECT") == (column in granted), column
        for write in ("INSERT", "UPDATE", "REFERENCES"):
            assert not priv("c", "sbam.account_approvals", column, write), (column, write)
    for write in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
        assert not priv("t", "sbam.account_approvals", None, write), write
    assert not priv("t", "sbam.account_approvals", None, "SELECT")  # no whole-table read
    # users: UPDATE is exactly this column list, portal_roles included; nothing else
    allowed = {
        "status",
        "portal_roles",
        "idp_sync_pending_at",
        "idp_synced_roles",
        "updated_at",
        "row_version",
    }
    with jw.root() as c:
        user_columns = [
            r[0]
            for r in c.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema='sbam' AND table_name='users'"
            ).fetchall()
        ]
    for column in user_columns:
        assert priv("c", "sbam.users", column, "UPDATE") == (column in allowed), column
    assert not priv("t", "sbam.users", None, "DELETE")
