# ruff: noqa: F811, E501
"""PRIVATE_ACTOR: private stores (assistant threads) written ATOMICALLY with the caller's current
session authority, on the PRIVATE-purpose root, through the joined customer command.

Boundary under test (`install_private_authority`): the PRIVATE runtime group has EXECUTE on exactly
three `bam_auth` routines (its own C0 proof, the admission capture, the lease routine) and the same
own-tenant authority-table interface COMMAND has; no other `bam_auth` routine, no DML on the
authority tables; COMMAND and READ/JOB still cannot reach the private stores or the private C0.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import threading
import time
import uuid
from typing import Any, cast

import pytest
from fastapi import FastAPI
from sbam_api.assistant import joined as assistant_joined
from sbam_api.assistant import service as assistant_service
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_contracts.projects import AssistantMessage, AssistantRole, AssistantThreadPut
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _runtime, _sessions
from test_token_budget_joined_postgres import _wait_for_lock_waiter
from test_workflows_joined_postgres import _enroll_fde, _fde_user, _new_fde

from test_token_budget_joined_postgres import _project  # isort: skip

PRIVATE_STORES = {
    "assistant_threads",
    "project_connections",
    "notifications",
    "notification_outbox",
    "audit_log",
}
# authority tables PRIVATE may row-lock through the single `updated_at` column (no DML, RLS tenant scope)
AUTHORITY_LOCKS = {
    "tenant_principal_bindings",
    "customer_security_epochs",
    "customer_session_admissions",
    "customer_session_leases",
}
GROUPS = {p: f"bam_rt_{p.value}" for p in PrincipalPurpose}
PRIVATE_ROUTINES = {
    "bam_auth.assert_private_credential_v1(uuid,bigint,text,oid,text)",
    "bam_auth.admission_capture_v1(text,text,text,uuid)",
}


def _app(world: World) -> FastAPI:
    return cast(FastAPI, world.gated.app)


def _msgs(*texts: str) -> dict[str, Any]:
    return {"messages": [{"id": f"m{i}", "role": "user", "text": t} for i, t in enumerate(texts)]}


def _put(
    world: World, token: str, pid: str, body: Any, key: str | None, if_match: str | None
) -> Any:
    headers: dict[str, str] = {}
    if key is not None:
        headers["Idempotency-Key"] = key
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(
        world, "PUT", f"/projects/{pid}/assistant-thread", token, json=body, headers=headers
    )


def _thread(world: World, pid: str, user: uuid.UUID) -> tuple[Any, ...] | None:
    with world.root() as root:
        return root.execute(
            "SELECT row_version, messages FROM sbam.assistant_threads "
            "WHERE tenant_id=%s AND project_id=%s AND user_id=%s",
            (TENANT_A, pid, user),
        ).fetchone()


@pytest.fixture
def joined(world: World) -> Any:
    time.sleep(1.2)  # a previous test's logout-all advanced the authentication horizon
    app = _app(world)
    app.state.joined_commands = _runtime(world)
    yield world
    app.state.joined_commands = None


def test_p01_the_private_group_has_exactly_the_reviewed_authority_surface(world: World) -> None:
    with world.root() as root:

        def executable(group: str) -> set[str]:
            rows = root.execute(
                "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='bam_auth' AND has_function_privilege(%s, p.oid, 'EXECUTE')",
                (group,),
            ).fetchall()
            return {str(r[0]) for r in rows}

        private = executable(GROUPS[PrincipalPurpose.PRIVATE])
        assert PRIVATE_ROUTINES < private  # its C0 and the capture ...
        extra = private - PRIVATE_ROUTINES
        assert len(extra) == 1 and next(iter(extra)).startswith("bam_auth.apply_lease_mutation_v1(")
        # ... and NOTHING else: no admit / revoke / hold / operator routine, no COMMAND C0
        for forbidden in ("admit_session", "revoke", "hold_", "operator", "assert_credential_v1"):
            assert not any(forbidden in r for r in private), forbidden
        command = executable(GROUPS[PrincipalPurpose.COMMAND])
        assert not any(
            "assert_private_credential_v1" in r for r in command
        )  # COMMAND cannot prove PRIVATE
        for purpose in (PrincipalPurpose.READ, PrincipalPurpose.JOB):
            if not root.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (GROUPS[purpose],)
            ).fetchone():
                continue  # this world provisions no such group
            # JOB legitimately holds ONLY the job-authority routines (installed with the joined interface); neither
            # READ nor JOB holds a customer joined-command routine (COMMAND/PRIVATE C0, admission capture, lease).
            held = {
                r for r in executable(GROUPS[purpose]) if "_job_" not in r and "job_run" not in r
            }
            assert not any(
                r.startswith(
                    ("bam_auth.assert_", "bam_auth.admission_capture", "bam_auth.apply_lease")
                )
                for r in held
            ), purpose  # READ/JOB: no joined-command routine
        # no DML on the authority tables for PRIVATE; only the one lock column
        for table in (
            "customer_session_leases",
            "customer_session_operations",
            "customer_session_admissions",
            "tenant_principal_bindings",
            "customer_security_epochs",
        ):
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert root.execute(
                    "SELECT has_table_privilege(%s, %s, %s)",
                    (GROUPS[PrincipalPurpose.PRIVATE], f"sbam.{table}", privilege),
                ).fetchone() == (False,), (table, privilege)


def test_p01b_private_can_only_touch_the_lock_column_of_the_rows_it_must_lock(world: World) -> None:
    """A row lock needs a column UPDATE privilege. PRIVATE gets EXACTLY `updated_at` on the four rows
    its handler re-verifies, and no table-level write and no other column anywhere in the schema."""
    group = GROUPS[PrincipalPurpose.PRIVATE]
    with world.root() as root:
        locked = {"tenants", "users", "projects", "project_members"}
        for table in locked:
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert root.execute(
                    "SELECT has_table_privilege(%s,%s,%s)", (group, f"sbam.{table}", privilege)
                ).fetchone() == (False,), (table, privilege)
        rows = root.execute(
            "SELECT table_name, column_name FROM information_schema.column_privileges "
            "WHERE grantee=%s AND table_schema='sbam' AND privilege_type IN ('UPDATE','INSERT')",
            (group,),
        ).fetchall()
        # every writable column PRIVATE has is a private store's own content, or exactly one `updated_at`
        # lock column on the four rows its handler re-verifies / the authority rows it holds
        lock_tables = locked | AUTHORITY_LOCKS
        unexpected = {(t, c) for t, c in rows if t in lock_tables and c != "updated_at"} | {
            (t, c) for t, c in rows if t not in lock_tables and t not in PRIVATE_STORES
        }
        assert not unexpected, unexpected
        assert {(t, c) for t, c in rows if t in lock_tables} == {
            (t, "updated_at") for t in lock_tables
        }


def test_p02_command_and_read_cannot_reach_the_private_store(world: World) -> None:
    for purpose in (PrincipalPurpose.COMMAND, PrincipalPurpose.READ):
        session = _sessions(world).for_tenant(TENANT_A, purpose)
        try:
            with pytest.raises(DBAPIError):  # permission denied for table assistant_threads
                session.execute(text("SELECT count(*) FROM sbam.assistant_threads"))
        finally:
            session.rollback()
            session.close()


def test_p03_default_off_then_joined_thread_put_is_atomic_with_the_private_root(
    world: World,
) -> None:
    time.sleep(1.2)
    fde = _new_fde(world)
    pid = _project(world, "p03", assign=fde)
    token = _enroll_fde(world, fde, "p03f")
    app = _app(world)
    app.state.joined_commands = None
    try:
        off = _put(world, token, pid, _msgs("hello"), None, '"0"')
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        assert off.headers["etag"] == '"1"'
        app.state.joined_commands = _runtime(world)
        ok = _put(world, token, pid, _msgs("hello", "again"), "key-p03-0001", '"1"')
        assert ok.status_code == 200, ok.text  # a joined command on the PRIVATE root
        assert ok.headers["etag"] == '"2"' and len(ok.json()["messages"]) == 2
        assert (
            _put(world, token, pid, _msgs("x"), "key-p03-0001", '"1"').status_code == 409
        )  # replay
        assert _put(world, token, pid, _msgs("x"), "key-p03-0002", None).status_code == 428
        assert _put(world, token, pid, _msgs("x"), "key-p03-0003", '"9"').status_code == 412
        row = _thread(world, pid, fde)
        assert row is not None and row[0] == 2 and len(row[1]) == 2  # refusals changed nothing
        noop = _put(world, token, pid, _msgs("hello", "again"), "key-p03-0004", '"2"')
        assert noop.status_code == 200 and noop.headers["etag"] == '"2"'  # unchanged: no write
        with world.root() as root:  # the command's journal row exists for the PRIVATE lease
            audit_row = root.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE action='ASSISTANT_THREAD_PUT_COMMAND' "
                "AND correlation_id='key-p03-0001'"
            ).fetchone()
            assert audit_row is not None and audit_row[0] == 1
    finally:
        app.state.joined_commands = None


def test_p04_a_stranger_and_an_unassigned_fde_never_reach_or_see_the_thread(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    stranger = _new_fde(world)
    pid = _project(world, "p04", assign=fde)
    token = _enroll_fde(world, fde, "p04f")
    assert _put(world, token, pid, _msgs("mine"), "key-p04-0001", '"0"').status_code == 200
    other = _enroll_fde(world, stranger, "p04s")
    assert (
        _put(world, other, pid, _msgs("theirs"), "key-p04-0002", '"0"').status_code == 404
    )  # route
    with pytest.raises(ApiError) as refused:  # and the command's own in-transaction guard
        assistant_joined.put_via_runtime(
            _runtime(world),
            _fde_user(stranger, "p04s"),
            uuid.UUID(pid),
            AssistantThreadPut(
                messages=[AssistantMessage(id="m0", role=AssistantRole.USER, text="theirs")]
            ),
            '"0"',
            "op-p04-direct",
        )
    assert refused.value.status == 404
    assert _thread(world, pid, stranger) is None  # nothing stored for the stranger
    mine = _thread(world, pid, fde)
    assert mine is not None and mine[1][0]["text"] == "mine"  # and the owner's thread is untouched


def test_p05_first_save_race_loser_is_a_precise_412_never_a_503(joined: World) -> None:
    """A (a joined command on the PRIVATE root) inserts the first thread and is held before COMMIT; B
    (HTTP, same user, joined) blocks on the unique index; after A commits, B gets the savepoint 412.
    """
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "p05", assign=fde)
    token_b = _enroll_fde(world, fde, "p05b")
    _enroll_fde(world, fde, "p05a")
    user_a = _fde_user(fde, "p05a")
    loser: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: loser.__setitem__(
            "res", _put(world, token_b, pid, _msgs("b"), "key-p05-b", '"0"')
        )
    )

    def business(session: Any) -> Any:
        require_fde_active(session, user_a, uuid.UUID(pid))
        out = assistant_service.apply_put(
            session,
            user_a,
            uuid.UUID(pid),
            AssistantThreadPut(
                messages=[AssistantMessage(id="m0", role=AssistantRole.USER, text="a")]
            ),
            '"0"',
            in_command=True,
        )
        thread.start()
        _wait_for_lock_waiter(world)
        assert "res" not in loser
        return out

    run_joined(
        _runtime(world),
        user_a,
        business,
        command="assistant_thread_put",
        payload=["p05"],
        key="op-p05-a",
        role=SessionRole.FDE,
        purpose=PrincipalPurpose.PRIVATE,
    )
    thread.join(60)
    assert loser["res"].status_code == 412, loser["res"].text
    row = _thread(world, pid, fde)
    assert row is not None and row[1][0]["text"] == "a"  # the winner's thread stands


def test_p06_revocation_first_denies_and_changes_nothing(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "p06", assign=fde)
    token = _enroll_fde(world, fde, "p06f")
    ok = _put(world, token, pid, _msgs("before"), "key-p06-0001", '"0"')
    assert ok.status_code == 200, ok.text  # an enrolled session's private command succeeds
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    denied = _put(world, token, pid, _msgs("after"), "key-p06-0002", '"1"')
    assert denied.status_code == 401
    row = _thread(world, pid, fde)
    assert row is not None and row[0] == 1 and row[1][0]["text"] == "before"  # nothing committed


def test_p07_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    joined: World,
) -> None:
    """The ATOMICITY the PRIVATE root exists for: the private write holds R0/R1 to COMMIT, a concurrent
    logout-all must WAIT (observed in pg_locks), the thread commits first, revocation completes after.
    """
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "p07", assign=fde)
    token = _enroll_fde(world, fde, "p07f")
    user = _fde_user(fde, "p07f")
    done: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: done.__setitem__(
            "status", _gated(world, "POST", "/auth/logout-all", token).status_code
        )
    )

    def business(session: Any) -> Any:
        thread.start()
        _wait_for_lock_waiter(world)
        assert "status" not in done  # revocation waiting, not yet committed
        require_fde_active(session, user, uuid.UUID(pid))
        return assistant_service.apply_put(
            session,
            user,
            uuid.UUID(pid),
            AssistantThreadPut(
                messages=[AssistantMessage(id="m0", role=AssistantRole.USER, text="atomic")]
            ),
            '"0"',
            in_command=True,
        )

    run_joined(
        _runtime(world),
        user,
        business,
        command="assistant_thread_put",
        payload=["p07"],
        key="op-p07-aaaa",
        role=SessionRole.FDE,
        purpose=PrincipalPurpose.PRIVATE,
    )
    thread.join(60)
    row = _thread(world, pid, fde)
    assert row is not None and row[1][0]["text"] == "atomic"  # committed first
    assert done.get("status") == 204  # revocation completed only afterwards
    assert _put(world, token, pid, _msgs("late"), "key-p07-late", '"1"').status_code == 401
