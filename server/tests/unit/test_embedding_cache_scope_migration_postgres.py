# ruff: noqa: E501
"""Migration 0112: the cache is cleared (it carries no project), the scope CHECKs and the two partial unique indexes hold,
and the downgrade restores the old tenant-wide key."""

import uuid

import psycopg
import pytest
from test_project_tenant_root_postgres import migrate, root_db, template

pytest_plugins = ("test_project_tenant_root_postgres",)


def test_mig0112_clears_scopes_and_downgrades(root_db: str) -> None:
    migrate(root_db, "upgrade", "0112_assistant_thread_lineage")
    t, p, q, u = (uuid.uuid4() for _ in range(4))
    with psycopg.connect(root_db, autocommit=True) as c:
        c.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,'t','ACTIVE',1)", (t,)
        )
        for project in (p, q):
            c.execute(
                "INSERT INTO sbam.projects(id,tenant_id,name,status,state,row_version) VALUES(%s,%s,%s,'ACTIVE','IDLE',1)",
                (project, t, f"p-{project}"),
            )
        c.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (u, t, str(u)),
        )
        c.execute(
            "INSERT INTO sbam.embedding_cache(id,tenant_id,text_sha256,model,dims,vector,row_version) VALUES(gen_random_uuid(),%s,'aa','m',4,'\\x00'::bytea,1)",
            (t,),
        )
    migrate(root_db, "upgrade", "head")
    insert = "INSERT INTO sbam.embedding_cache(id,tenant_id,project_id,visibility,owner_user_id,text_sha256,model,dims,vector,row_version) VALUES(gen_random_uuid(),%s,%s,%s,%s,'aa','m',4,'\\x00'::bytea,1)"
    with psycopg.connect(root_db, autocommit=True) as c:
        row = c.execute("SELECT count(*) FROM sbam.embedding_cache").fetchone()
        assert row is not None and row[0] == 0  # the old, project-less rows are gone
        c.execute(insert, (t, p, "PROJECT", None))
        c.execute(
            insert, (t, q, "PROJECT", None)
        )  # the same text in another project is another row
        c.execute(insert, (t, p, "PRIVATE", u))  # and a private one beside the project's
        for args in ((t, p, "PROJECT", None), (t, p, "PRIVATE", u)):
            with pytest.raises(psycopg.errors.UniqueViolation):
                c.execute(insert, args)
        for args in ((t, p, "PRIVATE", None), (t, p, "PROJECT", u), (t, p, "SHARED", None)):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(insert, args)
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            c.execute(insert, (t, uuid.uuid4(), "PROJECT", None))  # a project that does not exist
    migrate(root_db, "downgrade", "0112_assistant_thread_lineage")
    with psycopg.connect(root_db, autocommit=True) as c:
        cols = {
            r[0]
            for r in c.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema='sbam' AND table_name='embedding_cache'"
            ).fetchall()
        }
        assert not ({"project_id", "visibility", "owner_user_id"} & cols)
        c.execute(
            "INSERT INTO sbam.embedding_cache(id,tenant_id,text_sha256,model,dims,vector,row_version) VALUES(gen_random_uuid(),%s,'aa','m',4,'\\x00'::bytea,1)",
            (t,),
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute(
                "INSERT INTO sbam.embedding_cache(id,tenant_id,text_sha256,model,dims,vector,row_version) VALUES(gen_random_uuid(),%s,'aa','m',4,'\\x00'::bytea,1)",
                (t,),
            )
