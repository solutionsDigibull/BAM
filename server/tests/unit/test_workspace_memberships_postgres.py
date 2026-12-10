# ruff: noqa: S106, E501
"""0097 and the workspace-resolution routine on real PostgreSQL with real restricted LOGINs."""

import uuid
from typing import Any

import psycopg
import pytest
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.provisioning import install_barriers, install_platform_interface
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import DSN, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
BEFORE, THIS = "0096_remove_guc_rls_policy", "0097_workspace_memberships"
SUB = "11111111-1111-4111-8111-111111111111"
T1, T2, T3, T4 = (uuid.uuid4() for _ in range(4))
JOB, WS = "bam_pj_t", "bam_ws_t"


def _tenant(conn: Any, tid: uuid.UUID, name: str, st: str = "ACTIVE") -> None:
    conn.execute(
        "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,%s,1)", (tid, name, st)
    )


def _user(
    conn: Any,
    tid: uuid.UUID,
    status: str = "ACTIVE",
    roles: tuple[str, ...] = ("sbam-fde",),
    sub: str = SUB,
    deleted: bool = False,
) -> None:
    conn.execute(
        "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version,deleted_at) "
        "VALUES(%s,%s,%s,%s,%s,1,%s)",
        (uuid.uuid4(), tid, sub, list(roles), status, "now()" if False else None),
    )
    if deleted:
        conn.execute(
            "UPDATE sbam.users SET deleted_at=now() WHERE tenant_id=%s AND keycloak_sub=%s",
            (tid, sub),
        )


def test_ws_pg01_one_account_may_have_one_row_in_each_tenant_only(root_db: str) -> None:
    migrate(root_db, "upgrade", THIS)
    with psycopg.connect(root_db, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        _tenant(conn, T2, "B")
        _user(conn, T1)
        _user(conn, T2)  # the same subject in a second tenant: now allowed
        with pytest.raises(psycopg.errors.UniqueViolation):
            _user(conn, T1)  # but never two rows in ONE tenant
        names = {
            r[0]
            for r in conn.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid='sbam.users'::regclass AND contype='u'"
            )
        }
        assert "uq_users_tenant_keycloak_sub" in names and "uq_users_keycloak_sub" not in names


def test_ws_pg02_downgrade_is_refused_while_memberships_are_shared(root_db: str) -> None:
    migrate(root_db, "upgrade", THIS)
    with psycopg.connect(root_db, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        _tenant(conn, T2, "B")
        _user(conn, T1)
        _user(conn, T2)
    with pytest.raises(RuntimeError, match="several tenant memberships"):
        migrate(root_db, "downgrade", BEFORE)
    with psycopg.connect(root_db, autocommit=True) as conn:
        conn.execute("DELETE FROM sbam.users WHERE tenant_id=%s", (T2,))
    migrate(root_db, "downgrade", BEFORE)  # unshared: restores the global constraint
    with psycopg.connect(root_db, autocommit=True) as conn:
        assert conn.execute(
            "SELECT 1 FROM pg_constraint WHERE conname='uq_users_keycloak_sub'"
        ).fetchone()
    migrate(root_db, "upgrade", "head")


def _as(root_db: str, login: str, password: str) -> Any:
    base: dict[str, Any] = dict(psycopg.conninfo.conninfo_to_dict(root_db))
    base.update(user=login, password=password)
    return psycopg.connect(autocommit=True, **base)


def test_ws_pg03_routine_through_the_restricted_login(root_db: str) -> None:
    assert DSN is not None
    migrate(root_db, "upgrade", "head")
    with psycopg.connect(DSN, autocommit=True) as root:
        for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with psycopg.connect(root_db, autocommit=True) as conn:
            _tenant(conn, T1, "Alpha")
            _tenant(conn, T2, "Beta")
            _tenant(conn, T3, "Gamma", "SUSPENDED")
            _tenant(conn, T4, "Delta")
            _user(conn, T1, roles=("sbam-admin",))
            _user(conn, T2, status="INVITED")
            _user(conn, T3)  # suspended tenant: not eligible
            _user(conn, T4, status="DEACTIVATED")  # deactivated: not eligible
            _user(conn, T1, sub="other-account")  # someone else's row never appears
        with engine.begin() as conn:
            install_registry(conn)
            install_barriers(conn)
            install_platform_interface(
                conn, job_login=JOB, password="j", workspace_login=WS, workspace_password="w"
            )
        with _as(root_db, WS, "w") as ws:
            rows = ws.execute(
                "SELECT * FROM bam_platform.workspaces_for_subject_v1(%s)", (SUB,)
            ).fetchall()
            # ACTIVE users in ACTIVE tenants only: the INVITED row (Beta) is not selectable
            assert [(r[1], r[3], r[4]) for r in rows] == [("Alpha", ["sbam-admin"], "ACTIVE")]
            assert ws.execute(
                "SELECT count(*) FROM bam_platform.workspaces_for_subject_v1('nobody')"
            ).fetchone() == (0,)
            for bad in (None, "", "x" * 65):
                with pytest.raises(psycopg.errors.InvalidParameterValue):
                    ws.execute("SELECT * FROM bam_platform.workspaces_for_subject_v1(%s)", (bad,))
            # no table access and no other routine for this identity
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ws.execute("SELECT * FROM sbam.users")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ws.execute("SELECT * FROM sbam.tenants")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ws.execute("SELECT bam_platform.last_audit_written_v1('x')")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ws.execute("SELECT bam_platform.sole_tenant_of_sub(%s)", (SUB,))
        with _as(root_db, JOB, "j") as job:  # the job login cannot list workspaces
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                job.execute("SELECT * FROM bam_platform.workspaces_for_subject_v1(%s)", (SUB,))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                job.execute("SELECT bam_platform.sole_tenant_of_sub(%s)", (SUB,))
        with psycopg.connect(
            root_db, autocommit=True
        ) as conn:  # audit attribution: ambiguous -> NULL
            _user(conn, T4, status="ACTIVE", sub="two-tenant")
            _user(conn, T2, sub="two-tenant")
            _user(conn, T1, sub="one-tenant")
        with _as(root_db, JOB, "j") as job:
            written = job.execute(
                "SELECT * FROM bam_platform.import_audit_events_v1('keycloak_event',%s::jsonb,NULL)",
                (
                    '[{"event_id":"e1","actor_id":"a","action":"X","correlation_id":"c","about_sub":"two-tenant"},'
                    '{"event_id":"e2","actor_id":"a","action":"X","correlation_id":"c","about_sub":"one-tenant"}]',
                ),
            ).fetchall()
            assert len(written) == 2
        with psycopg.connect(root_db, autocommit=True) as conn:
            got: dict[Any, Any] = dict(
                conn.execute(
                    "SELECT entity_id,tenant_id FROM sbam.audit_log WHERE entity_type='keycloak_event'"
                ).fetchall()
            )
            assert got["e1"] is None and got["e2"] == T1
    finally:
        engine.dispose()
        with psycopg.connect(root_db, autocommit=True) as conn:
            conn.execute("DROP OWNED BY bam_guard_owner CASCADE")
            conn.execute("DROP OWNED BY bam_platform_owner CASCADE")
            conn.execute(f"DROP OWNED BY {JOB}")
            conn.execute(f"DROP OWNED BY {WS}")
        with psycopg.connect(DSN, autocommit=True) as root:
            for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
                root.execute(f"DROP ROLE IF EXISTS {role}")
