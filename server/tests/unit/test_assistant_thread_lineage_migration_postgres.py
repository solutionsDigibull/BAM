# ruff: noqa: E501, S608, F811, F401
"""Migration 0111: existing assistant threads are backfilled (owner = user; bound to the user's current assignment, or stale
when there is none), the CHECKs and the retiring FK hold, and the downgrade restores the old shape.
"""

import uuid

import psycopg
import pytest
from test_project_tenant_root_postgres import migrate, root_db, template

pytest_plugins = ("test_project_tenant_root_postgres",)


def test_mig0111_backfill_check_fk_and_downgrade(root_db: str) -> None:
    migrate(root_db, "upgrade", "0110_job_grant_tenant_scope")
    t, p, assigned, removed, member = (uuid.uuid4() for _ in range(5))
    with psycopg.connect(root_db, autocommit=True) as c:
        c.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,'t','ACTIVE',1)", (t,)
        )
        c.execute(
            "INSERT INTO sbam.projects(id,tenant_id,name,status,state,row_version) VALUES(%s,%s,'p','ACTIVE','IDLE',1)",
            (p, t),
        )
        for u in (assigned, removed):
            c.execute(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
                (u, t, str(u)),
            )
        c.execute(
            "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version) VALUES(%s,%s,%s,%s,'FDE',1)",
            (member, t, p, assigned),
        )
        for u in (assigned, removed):
            c.execute(
                "INSERT INTO sbam.assistant_threads(id,tenant_id,project_id,user_id,messages,row_version) VALUES(gen_random_uuid(),%s,%s,%s,'[]'::jsonb,1)",
                (t, p, u),
            )
    migrate(root_db, "upgrade", "head")
    with psycopg.connect(root_db, autocommit=True) as c:
        rows = {
            r[0]: [r[1], r[2], r[3]]
            for r in c.execute(
                "SELECT user_id, (owner_user_id=user_id)::text, visibility, membership_id::text FROM sbam.assistant_threads WHERE tenant_id=%s",
                (t,),
            ).fetchall()
        }
        assert rows[assigned] == [
            "true",
            "PRIVATE",
            str(member),
        ]  # still assigned: bound to that assignment
        assert rows[removed] == ["true", "PRIVATE", None]  # no assignment: stale from the start
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute(
                "UPDATE sbam.assistant_threads SET visibility='PROJECT' WHERE user_id=%s",
                (assigned,),
            )
        c.execute("DELETE FROM sbam.project_members WHERE id=%s", (member,))
        assert (
            c.execute(
                "SELECT membership_id FROM sbam.assistant_threads WHERE user_id=%s", (assigned,)
            ).fetchone()[0]
            is None
        )
    migrate(root_db, "downgrade", "0110_job_grant_tenant_scope")
    with psycopg.connect(root_db, autocommit=True) as c:
        cols = {
            r[0]
            for r in c.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema='sbam' AND table_name='assistant_threads'"
            ).fetchall()
        }
        assert not ({"visibility", "owner_user_id", "membership_id"} & cols)
        assert (
            c.execute(
                "SELECT count(*) FROM sbam.assistant_threads WHERE tenant_id=%s", (t,)
            ).fetchone()[0]
            == 2
        )
