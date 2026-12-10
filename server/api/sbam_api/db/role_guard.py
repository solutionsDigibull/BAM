"""Refuse to serve as a privileged database role (audit R10).

The runtime must be a plain, non-owner role: an owner bypasses grants and any RLS that is not
FORCEd, a superuser or BYPASSRLS role bypasses everything, and CREATE on the schema lets a
compromised process add objects. The check reads the catalog as the connected role.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

_SQL = text("""
    SELECT r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb,
           COALESCE(has_schema_privilege(current_user, n.oid, 'CREATE'), false) AS can_create,
           EXISTS (SELECT 1 FROM pg_class c
                   WHERE c.relnamespace = n.oid AND c.relowner = r.oid) AS owns_objects,
           COALESCE(n.nspowner = r.oid, false) AS owns_schema
    FROM pg_roles r
    LEFT JOIN pg_namespace n ON n.nspname = 'sbam'
    WHERE r.rolname = current_user
    """)

_LABELS = {
    "rolsuper": "superuser",
    "rolbypassrls": "BYPASSRLS",
    "rolcreaterole": "CREATEROLE",
    "rolcreatedb": "CREATEDB",
    "can_create": "CREATE on schema sbam",
    "owns_objects": "owner of objects in schema sbam",
    "owns_schema": "owner of schema sbam",
}


def privilege_problems(conn: Connection) -> list[str]:
    """Every reason the connected role is too powerful; empty = a plain runtime role."""
    if conn.dialect.name != "postgresql":
        return []
    row = conn.execute(_SQL).mappings().first()
    if row is None:  # cannot see itself: fail closed
        return ["the connected role could not be read from pg_roles"]
    return [label for key, label in _LABELS.items() if row[key]]


def assert_plain_runtime_role(engine: Engine) -> None:
    with engine.connect() as conn:
        problems = privilege_problems(conn)
    if problems:
        raise RuntimeError(
            "the database role this process connects as is too privileged for runtime: "
            + ", ".join(problems)
            + ". Connect as the non-owner runtime role (sbam_app / a fixed tenant LOGIN)."
        )
