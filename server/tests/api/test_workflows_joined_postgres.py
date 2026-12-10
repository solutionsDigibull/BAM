# ruff: noqa: F811, E501
"""Batch 1: Workflow rename through the JOINED customer command, on real restricted COMMAND logins.

Default OFF stays the guarded path; with `app.state.joined_commands` set the PATCH route runs one
joined command (authority held to commit, FDE assignment and active project re-verified FOR SHARE in
the same transaction). Two-connection proofs: revocation-first and command-first.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.workflows import service
from sbam_contracts.projects import WorkflowRename, WorkflowSummary
from test_auth import ISSUER
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    ADMIN_A,
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import BOUNDARY, FENCE, _sessions, _token


def _runtime(world: World) -> JoinedCommandRuntime:
    return JoinedCommandRuntime(_sessions(world), ISSUER, BOUNDARY, FENCE)


def _fde_token(world: World, fde: uuid.UUID, sid: str) -> str:
    return world.realm.token(
        fde,
        tenant_id=[str(TENANT_A)],
        sid=sid,
        azp="sbam-fde",
        acr="1",
        auth_time=int(datetime.now(UTC).timestamp()),
        email="f@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-fde"]},
    )


def _fde_user(fde: uuid.UUID, sid: str) -> CurrentUser:
    return CurrentUser(
        user_id=fde,
        keycloak_sub=str(fde),
        tenant_id=TENANT_A,
        roles=frozenset({"sbam-fde"}),
        session_id=sid,
        client_id="sbam-fde",
        acr="1",
        email="f@example.test",
        email_verified=True,
        auth_time=int(datetime.now(UTC).timestamp()),
    )


def _enroll_fde(world: World, fde: uuid.UUID, sid: str) -> str:
    """First-sight central registration of this FDE session (its admission + lease), like the admin's
    routed GETs: a joined command for an un-enrolled sid fails closed (401). Returns the token."""
    token = _fde_token(world, fde, sid)
    assert _gated(world, "GET", "/projects", token).status_code == 200
    return token


def _new_fde(world: World) -> uuid.UUID:
    fde = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (fde, TENANT_A, str(fde)),
        )
    return fde


def _seed(world: World, tag: str, *, assign: uuid.UUID | None) -> tuple[str, uuid.UUID]:
    """A project (admin, joined) with `assign` as its FDE and one Workflow row; (project id, workflow id)."""
    admin = _token(world, "wf-admin-" + tag)
    made = _gated(
        world,
        "POST",
        "/admin/projects",
        admin,
        json={"name": "WF " + tag},
        headers={"Idempotency-Key": "key-wf-p-" + tag},
    )
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    if assign is not None:
        ok = _gated(
            world,
            "PUT",
            f"/admin/projects/{pid}/members",
            admin,
            json={"user_ids": [str(assign)]},
            headers={"Idempotency-Key": "key-wf-m-" + tag},
        )
        assert ok.status_code == 200, ok.text
    wid = uuid.uuid4()
    with world.root() as root:
        # the sow_versions parent chain is out of scope here: drop only the workflows->sow_versions FK
        # in this disposable database so a Workflow row can be seeded directly
        for (name,) in root.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid='sbam.workflows'::regclass "
            "AND contype='f' AND confrelid='sbam.sow_versions'::regclass"
        ).fetchall():
            root.execute(f'ALTER TABLE sbam.workflows DROP CONSTRAINT "{name}"')
        root.execute(
            "INSERT INTO sbam.workflows(id,tenant_id,project_id,sow_version_id,major,version,name,"
            "state,row_version,created_by) VALUES(%s,%s,%s,%s,1,'1.0.0','Ledger','ISATVON_REVIEW',1,'SYSTEM')",
            (wid, TENANT_A, pid, uuid.uuid4()),
        )
        cols = list(WorkflowSummary.model_fields)
        row = root.execute(
            f"SELECT {','.join(cols)} FROM sbam.workflows WHERE id=%s",  # noqa: S608 (model field names)
            (wid,),
        ).fetchone()
    assert row is not None
    WorkflowSummary.model_validate(
        dict(zip(cols, row, strict=True))
    )  # the API's own model accepts it
    return pid, wid


def _name(world: World, wid: uuid.UUID) -> str:
    with world.root() as root:
        row = root.execute("SELECT name FROM sbam.workflows WHERE id=%s", (wid,)).fetchone()
        assert row is not None and isinstance(row[0], str)
        return row[0]


def _audit(world: World, action: str, correlation: str) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (action, correlation),
        ).fetchone()
        assert row is not None and isinstance(row[0], int)
        return row[0]


def _rename(
    world: World,
    token: str,
    pid: str,
    wid: uuid.UUID,
    name: str,
    key: str | None,
    if_match: str | None,
) -> Any:
    headers: dict[str, str] = {}
    if key is not None:
        headers["Idempotency-Key"] = key
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(
        world,
        "PATCH",
        f"/projects/{pid}/workflows/{wid}",
        token,
        json={"name": name},
        headers=headers,
    )


def test_w01_default_off_uses_the_guarded_path_and_joined_route_commits_everything_together(
    world: World,
) -> None:
    time.sleep(1.2)
    fde = _new_fde(world)
    app = world.gated_app
    app.state.joined_commands = None
    try:
        pid, wid = _seed(world, "w01", assign=fde)  # admin writes run joined only if mounted
        token = _enroll_fde(world, fde, "w01f")
        off = _rename(world, token, pid, wid, "Default Off", None, '"1"')
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        assert _name(world, wid) == "Default Off" and off.headers["etag"] == '"2"'
        app.state.joined_commands = _runtime(world)
        key = "key-w01-0001"
        ok = _rename(world, token, pid, wid, "Joined Name", key, '"2"')
        assert ok.status_code == 200, ok.text
        assert ok.json()["name"] == "Joined Name" and ok.headers["etag"] == '"3"'
        assert _name(world, wid) == "Joined Name"
        assert _audit(world, "WORKFLOW_RENAMED", key) == 1  # business audit shares the command's id
        assert _audit(world, "WORKFLOW_RENAME_COMMAND", key) == 1  # and the command's own audit row
        again = _rename(world, token, pid, wid, "Joined Name", key, '"2"')
        assert again.status_code == 409  # replay: nothing repeated
        assert _audit(world, "WORKFLOW_RENAMED", key) == 1
    finally:
        app.state.joined_commands = None


def test_w02_precise_business_errors_survive_the_joined_runner(world: World) -> None:
    time.sleep(1.2)
    fde = _new_fde(world)
    stranger = _new_fde(world)
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    try:
        pid, wid = _seed(world, "w02", assign=fde)
        token = _enroll_fde(world, fde, "w02f")
        assert _rename(world, token, pid, wid, "X1", "key-w02-0001", None).status_code == 428
        assert _rename(world, token, pid, wid, "X2", "key-w02-0002", '"9"').status_code == 412
        assert _name(world, wid) == "Ledger"
        with world.root() as root:
            root.execute("UPDATE sbam.workflows SET state='FROZEN' WHERE id=%s", (wid,))
        assert _rename(world, token, pid, wid, "X3", "key-w02-0003", '"1"').status_code == 423
        with world.root() as root:
            root.execute("UPDATE sbam.workflows SET state='ISATVON_REVIEW' WHERE id=%s", (wid,))
        missing = _rename(world, token, pid, uuid.uuid4(), "X4", "key-w02-0004", '"1"')
        assert missing.status_code == 404
        other = _enroll_fde(world, stranger, "w02s")  # enrolled, but not assigned to the project
        assert _rename(world, other, pid, wid, "X5", "key-w02-0005", '"1"').status_code == 404
        assert _name(world, wid) == "Ledger"
        with world.root() as root:
            root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (pid,))
        assert _rename(world, token, pid, wid, "X6", "key-w02-0006", '"1"').status_code == 409
        assert _name(world, wid) == "Ledger"
    finally:
        app.state.joined_commands = None


def test_w03_revocation_first_denies_and_changes_nothing(world: World) -> None:
    time.sleep(1.2)
    fde = _new_fde(world)
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    try:
        pid, wid = _seed(world, "w03", assign=fde)
        token = _enroll_fde(world, fde, "w03f")
        ok = _rename(world, token, pid, wid, "Before Revoke", "key-w03-0000", '"1"')
        assert ok.status_code == 200, ok.text  # an enrolled session's joined command succeeds
        assert _name(world, wid) == "Before Revoke"
        assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
        denied = _rename(world, token, pid, wid, "Never", "key-w03-0001", '"2"')
        assert denied.status_code == 401
        assert _name(world, wid) == "Before Revoke"  # the revoked command changed nothing
        assert _audit(world, "WORKFLOW_RENAMED", "key-w03-0001") == 0
    finally:
        app.state.joined_commands = None


def test_w04_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    world: World,
) -> None:
    """The command holds R0/R1 (and the member/project/workflow locks) to COMMIT; a concurrent
    logout-all must WAIT (observed in pg_locks) and only revoke after the rename committed."""
    time.sleep(1.2)
    fde = _new_fde(world)
    pid, wid = _seed(world, "w04", assign=fde)
    token = _enroll_fde(world, fde, "w04f")
    user = _fde_user(fde, "w04f")
    done: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: done.__setitem__(
            "status", _gated(world, "POST", "/auth/logout-all", token).status_code
        )
    )

    def business(session: Any) -> uuid.UUID:
        thread.start()
        waited = False
        for _ in range(100):  # the revoker must be blocked behind our R0 share lock
            with world.root() as root:
                row = root.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                    "AND datname=%s",
                    (world.database,),
                ).fetchone()
                assert row is not None
                waited = bool(row[0])
            if waited:
                break
            time.sleep(0.05)
        assert waited and "status" not in done  # revocation waiting, not yet committed
        require_fde_active(session, user, uuid.UUID(pid))
        return service.apply_rename(
            session,
            user,
            uuid.UUID(pid),
            wid,
            WorkflowRename(name="Ordered"),
            '"1"',
            correlation_id="op-w04-aaaa",
        ).id

    got = run_joined(
        _runtime(world),
        user,
        business,
        command="workflow_rename",
        payload=[pid, str(wid), "Ordered", '"1"'],
        key="op-w04-aaaa",
        role=SessionRole.FDE,
    )
    thread.join(60)
    assert got == wid and _name(world, wid) == "Ordered"
    assert done.get("status") == 204  # revocation completed only after the command committed
    with pytest.raises(ApiError):  # and every later command is refused
        run_joined(
            _runtime(world),
            user,
            lambda s: None,
            command="workflow_rename",
            payload="late",
            key="op-w04-late",
            role=SessionRole.FDE,
        )
    assert _name(world, wid) == "Ordered"
