"""Frozen SQL surface/privilege regression; not actual PostgreSQL execution proof."""

import ast
import inspect

import pytest
from sbam_api.db.auth_command_sql import (
    AUTHORITY_ROUTINE_SIGNATURES,
    CREDENTIAL_SIGNATURE,
    CREDENTIAL_SQL,
    PRIVATE_CREDENTIAL_SIGNATURE,
    PRIVATE_CREDENTIAL_SQL,
    credential_ddl,
    private_credential_ddl,
)


def test_auth_sql_emits_no_caller_or_raw_critical_dml_grants() -> None:
    statements = credential_ddl()
    assert statements[0] == "CREATE SCHEMA bam_auth AUTHORIZATION bam_auth_owner"
    assert AUTHORITY_ROUTINE_SIGNATURES == ()
    assert CREDENTIAL_SIGNATURE == "bam_auth.assert_credential_v1(uuid,bigint,text,oid,text)"
    assert "CREATE OR REPLACE" not in "\n".join(statements)
    assert "TO PUBLIC" not in "\n".join(statements)
    assert not any("ON sbam." in statement for statement in statements)
    assert all(
        "GRANT EXECUTE" not in statement or "TO bam_auth_owner" in statement
        for statement in statements
    )


@pytest.mark.parametrize(
    "expected",
    [
        "SECURITY DEFINER",
        "VOLATILE",
        "SET search_path=pg_catalog,pg_temp",
        "FROM bam_guard.tenant_binding()",
        "session_user::text IS DISTINCT FROM p_login",
        "observed_oid IS DISTINCT FROM p_role_oid",
        "current_database()::text IS DISTINCT FROM p_database",
        "binding_row.tenant_id IS DISTINCT FROM p_tenant",
        "binding_row.credential_generation IS DISTINCT FROM p_generation",
        "binding_row.purpose IS DISTINCT FROM 'command'::text",
        "checked_clock >= binding_until",
        "root_xid := pg_current_xact_id()",
        "REVOKE ALL ON FUNCTION",
        "FROM PUBLIC",
        "USING ERRCODE='28000'",
    ],
)
def test_auth_credential_sql_has_fixed_scope_and_privilege_checks(expected: str) -> None:
    assert expected in CREDENTIAL_SQL


def test_auth_credential_sql_clock_and_role_are_read_after_guard_wait() -> None:
    assert CREDENTIAL_SQL.index("FROM bam_guard.tenant_binding()") < CREDENTIAL_SQL.index(
        "SELECT r.oid"
    )
    assert CREDENTIAL_SQL.index("FROM bam_guard.tenant_binding()") < CREDENTIAL_SQL.index(
        "checked_clock := clock_timestamp()"
    )
    assert CREDENTIAL_SQL.index("root_xid := pg_current_xact_id()") < CREDENTIAL_SQL.index(
        "checked_clock := clock_timestamp()"
    )
    assert "current_setting" not in CREDENTIAL_SQL and "EXECUTE " not in CREDENTIAL_SQL


def test_auth_sql_module_has_no_install_or_connection_action() -> None:
    from sbam_api.db import auth_command_sql

    tree = ast.parse(inspect.getsource(auth_command_sql))
    assert not any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in tree.body)
    assert [node.name for node in tree.body if isinstance(node, ast.FunctionDef)] == [
        "credential_ddl",
        "private_credential_ddl",  # the PRIVATE purpose's own C0 routine (emits text only)
    ]


def test_private_credential_routine_is_the_command_body_bound_to_private_only() -> None:
    """The COMMAND routine stays frozen to 'command'; the PRIVATE routine is the identical body with
    its own name bound to 'private', so each purpose proves only its own binding."""
    assert PRIVATE_CREDENTIAL_SIGNATURE == (
        "bam_auth.assert_private_credential_v1(uuid,bigint,text,oid,text)"
    )
    assert "'command'::text" in CREDENTIAL_SQL and "'private'::text" not in CREDENTIAL_SQL
    assert "'private'::text" in PRIVATE_CREDENTIAL_SQL
    assert "'command'" not in PRIVATE_CREDENTIAL_SQL
    assert "assert_credential_v1" not in PRIVATE_CREDENTIAL_SQL
    assert PRIVATE_CREDENTIAL_SQL.count("assert_private_credential_v1") >= 3
    assert private_credential_ddl() == (PRIVATE_CREDENTIAL_SQL,)
    assert "GRANT" not in PRIVATE_CREDENTIAL_SQL  # no caller grant here: install_private_authority
