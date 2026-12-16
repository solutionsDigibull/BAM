# ruff: noqa: E501
"""Actual PG: 0106 JOB authority, denied paths (in-DB refusal, EXECUTE denial, missing grant).

The 0106 grant/journal tables come from the ORM models (temporal/models.py) on the owned fixture, with a
minimal sbam.tenants parent. Each test creates them inside its own transaction and rolls back, so the
shared fixture is unchanged. The ALLOWED path (create grant -> capture -> apply -> renew -> revoke) needs
tenant/project/user rows and is NOT covered here.
"""

from collections.abc import Iterator
from typing import Any, cast

import pytest
from sbam_api.db.auth_job_sql import (
    JOB_CREDENTIAL_SQL,
    OPERATION_SIGNATURE,
    OWNER_GRANTS,
    OWNERSHIP,
    ROUTINES_SQL,
)
from sbam_api.temporal.models import (
    JobOperation,
    JobRunGrant,
    JobRunLineage,
    JobSpawnPolicy,
    JobSystemScope,
)
from sqlalchemy import Column, Engine, Table, Text, Uuid, text
from sqlalchemy.exc import DBAPIError

from .test_central_identity_security_pg import (
    _stack_up as _stack_up,  # owned PG, not the compose stack
)
from .test_guarded_session_mutations_pg import (
    _base_database as _base_database,
)
from .test_guarded_session_mutations_pg import (
    database as database,  # caller_tenant stub
)

pytestmark = pytest.mark.integration

GOOD_FP = "a" * 64


@pytest.fixture(scope="module")
def job_fixture(database: tuple[Engine, Engine, Any]) -> Iterator[tuple[Engine, Any]]:
    owner, _probe, tables = database
    metadata = tables["customer_session_admissions"].metadata
    if "sbam.tenants" not in metadata.tables:
        Table(
            "tenants",
            metadata,
            Column("id", Uuid, primary_key=True),
            Column("status", Text, nullable=False, server_default="ACTIVE"),
        )
    for model in (JobRunGrant, JobOperation, JobRunLineage, JobSpawnPolicy, JobSystemScope):
        key = f"sbam.{model.__tablename__}"
        if key not in metadata.tables:
            cast(Table, model.__table__).to_metadata(metadata)
    yield owner, metadata


def _job_tables(connection: Any, metadata: Any) -> None:
    for name in (
        "sbam.tenants",
        "sbam.job_run_grants",
        "sbam.job_operations",
        "sbam.job_run_lineage",
        "sbam.job_spawn_policy",
        "sbam.job_system_scopes",
    ):
        metadata.tables[name].create(connection, checkfirst=True)


def _install(connection: Any, metadata: Any) -> None:
    connection.exec_driver_sql(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='bam_auth_owner') "
        "THEN CREATE ROLE bam_auth_owner NOLOGIN; END IF; END $$",
        execution_options={"no_parameters": True},
    )
    _job_tables(connection, metadata)
    # The definer needs USAGE on sbam to compile the %ROWTYPE declarations, and the job-table grant.
    # The rest of OWNER_GRANTS names columns of the REAL parents (projects.status, users.portal_roles)
    # that these minimal stub parents do not have; the denied paths never read them, so they are omitted.
    # the central-authority install grants these to the definer; the stub caller_tenant is the fixture's
    for statement in (
        "GRANT USAGE ON SCHEMA sbam TO bam_auth_owner",
        "GRANT USAGE ON SCHEMA bam_auth TO bam_auth_owner",
        "GRANT EXECUTE ON FUNCTION bam_auth.caller_tenant_v1() TO bam_auth_owner",
        "GRANT SELECT ON sbam.customer_session_admissions TO bam_auth_owner",
        *OWNER_GRANTS[
            :4
        ],  # the job-table grants (revoke, select/insert, lifecycle-column update, journal/lineage)
    ):
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    connection.exec_driver_sql(JOB_CREDENTIAL_SQL, execution_options={"no_parameters": True})
    connection.exec_driver_sql(ROUTINES_SQL, execution_options={"no_parameters": True})
    for statement in OWNERSHIP:
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
    connection.exec_driver_sql(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='job_probe') "
        "THEN CREATE ROLE job_probe NOLOGIN; END IF; END $$",
        execution_options={"no_parameters": True},
    )
    connection.exec_driver_sql("GRANT USAGE ON SCHEMA bam_auth TO job_probe")
    connection.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION {OPERATION_SIGNATURE} TO job_probe")
    connection.exec_driver_sql("GRANT USAGE ON SCHEMA sbam TO job_probe")


def _sqlstate(exc: DBAPIError) -> str:
    return str(getattr(exc.orig, "sqlstate", ""))


def test_non_hex_fingerprint_is_refused_in_the_database(job_fixture: tuple[Engine, Any]) -> None:
    owner, metadata = job_fixture
    with owner.connect() as connection:
        trans = connection.begin()
        try:
            _install(connection, metadata)
            connection.execute(text("SET LOCAL ROLE job_probe"))
            for bad in ("Z" * 64, "a" * 63, "g" * 64, "A" * 64):
                savepoint = connection.begin_nested()  # a refused call aborts only its savepoint
                with pytest.raises(DBAPIError) as caught:
                    connection.execute(
                        text(
                            "SELECT bam_auth.apply_job_operation_v1('wf','run','act',:fp,'allow','r')"
                        ),
                        {"fp": bad},
                    )
                assert _sqlstate(caught.value) == "SBAUT", str(caught.value.orig)
                savepoint.rollback()
        finally:
            trans.rollback()


def test_call_without_a_live_run_grant_is_refused(job_fixture: tuple[Engine, Any]) -> None:
    owner, metadata = job_fixture
    with owner.connect() as connection:
        trans = connection.begin()
        try:
            _install(connection, metadata)
            connection.execute(text("SET LOCAL ROLE job_probe"))
            with pytest.raises(DBAPIError) as caught:
                connection.execute(
                    text(
                        "SELECT bam_auth.apply_job_operation_v1('wf-missing','run-missing','act',:fp,'allow','r')"
                    ),
                    {"fp": GOOD_FP},
                )
            assert _sqlstate(caught.value) == "SBAUT"
        finally:
            trans.rollback()


def test_unauthorized_role_cannot_execute_the_job_routine(job_fixture: tuple[Engine, Any]) -> None:
    owner, metadata = job_fixture
    with owner.connect() as connection:
        trans = connection.begin()
        try:
            _install(connection, metadata)
            connection.execute(text("CREATE ROLE job_outsider NOLOGIN"))
            connection.execute(text("GRANT USAGE ON SCHEMA bam_auth TO job_outsider"))
            connection.execute(text("SET LOCAL ROLE job_outsider"))
            with pytest.raises(DBAPIError) as caught:
                connection.execute(
                    text(
                        "SELECT bam_auth.apply_job_operation_v1('wf','run','act',:fp,'allow','r')"
                    ),
                    {"fp": GOOD_FP},
                )
            assert _sqlstate(caught.value) == "42501"  # insufficient_privilege: no EXECUTE granted
        finally:
            trans.rollback()
