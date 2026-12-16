# ruff: noqa: E501, S608
"""C4a PRIVATE relay on the routing-ON world (real restricted PRIVATE/JOB logins): an intent appended by a job is fanned
out to the project's CURRENT members exactly once; the relay writes nothing but notifications and the intent's delivery
state; PRIVATE can mark delivery but never rewrite an intent; a JOB can neither write notifications nor list members.
"""

import uuid
from typing import Any

import pytest
from sbam_api.core.private_relay import run_private_relay
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.notifications.relay import dispatch
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_contracts.exports import export_workflow_id
from sqlalchemy import event, text
from test_account_approval_joined_postgres import _rows
from test_db_routing_on_postgres import TENANT_A, TENANT_B, World, world


def _sessions(world: World) -> RoutedSessions:
    return RoutedSessions(world.manager, mode=RoutingMode.ON)


def _project(world: World, tenant: uuid.UUID = TENANT_A) -> uuid.UUID:
    pid = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.projects(id,tenant_id,name,status,state,row_version) VALUES(%s,%s,%s,'ACTIVE','IDLE',1)",
            (pid, tenant, "N " + uuid.uuid4().hex[:8]),
        )
    return pid


def _member(
    world: World, project: uuid.UUID, tenant: uuid.UUID = TENANT_A, status: str = "ACTIVE"
) -> uuid.UUID:
    user = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(%s,%s,%s,'{sbam-fde}',%s,1)",
            (user, tenant, str(user), status),
        )
        root.execute(
            "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version) VALUES(gen_random_uuid(),%s,%s,%s,'FDE',1)",
            (tenant, project, user),
        )
    return user


def _admin(world: World, tenant: uuid.UUID = TENANT_A, status: str = "ACTIVE") -> uuid.UUID:
    """A tenant admin: no project_members row -- `_active_admins` reads the tenant's users directly."""
    user = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(%s,%s,%s,'{sbam-admin}',%s,1)",
            (user, tenant, str(user), status),
        )
    return user


def _budget_intent(
    world: World,
    project: Any,
    *,
    tenant: uuid.UUID = TENANT_A,
    level: str = "FIRST_ALERT",
    scope_kind: str = "WORKFLOW",
    used: int = 600,
    cap: int = 1000,
    percent: int = 60,
    key: str = "WORKFLOW:FIRST_ALERT",
    extra_override: str | None = None,
) -> uuid.UUID:
    """The intent id. `extra_override`, given, replaces the whole `extra` object (to test refusal)."""
    audit, intent = uuid.uuid4(), uuid.uuid4()
    extra = (
        extra_override
        if extra_override is not None
        else (
            f'{{"key": "{key}", "level": "{level}", "scope_kind": "{scope_kind}", '
            f'"used": {used}, "cap": {cap}, "percent": {percent}}}'
        )
    )
    shown = "null" if project is None else f'"{project}"'
    payload = (
        f'{{"project_id": {shown}, "workflow_id": null, "kind": "token_budget_alert", '
        f'"ref_ids": [], "extra": {extra}}}'
    )
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id) VALUES(%s,%s,'job','LLM_BUDGET_ALERTED','project',%s,'relay-test')",
            (audit, tenant, str(project)),
        )
        root.execute(
            "INSERT INTO sbam.notification_outbox(id,tenant_id,audit_id,type,payload,attempts) VALUES(%s,%s,%s,%s,%s::json,0)",
            (intent, tenant, audit, "notification_intent.token_budget_alert", payload),
        )
    return intent


def _notif_rows(world: World, user: uuid.UUID) -> Any:
    return _rows(world, "SELECT type, title, body FROM sbam.notifications WHERE user_id=%s", user)


def _intent(
    world: World,
    project: Any,
    *,
    tenant: uuid.UUID = TENANT_A,
    kind: str = "notification_intent.export_ready",
) -> tuple[uuid.UUID, uuid.UUID]:
    """(intent id, the run it refers to). No workflow row exists in this world, so the intent carries a null workflow id;
    delivery is keyed by the run."""
    run, audit, intent = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    shown = "null" if project is None else f'"{project}"'
    payload = f'{{"project_id": {shown}, "workflow_id": null, "kind": "export_ready", "ref_ids": ["{run}"]}}'
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id) VALUES(%s,%s,'job','EXPORTED','workflow',%s,'relay-test')",
            (audit, tenant, str(run)),
        )
        root.execute(
            "INSERT INTO sbam.notification_outbox(id,tenant_id,audit_id,type,payload,attempts) VALUES(%s,%s,%s,%s,%s::json,0)",
            (intent, tenant, audit, kind, payload),
        )
    return intent, run


def _relay(world: World, tenant: uuid.UUID = TENANT_A) -> Any:
    return run_private_relay(_sessions(world), tenant, lambda s: dispatch(s, tenant))


def _recipients(world: World, run: uuid.UUID) -> set[uuid.UUID]:
    rows = _rows(
        world,
        "SELECT user_id FROM sbam.notifications WHERE temporal_workflow_id=%s",
        export_workflow_id(run),
    )
    return {r[0] for r in rows}


def _dispatched(world: World, intent: uuid.UUID) -> Any:
    return _rows(
        world,
        "SELECT dispatched_at IS NOT NULL, attempts, last_error FROM sbam.notification_outbox WHERE id=%s",
        intent,
    )[0]


def test_rel01_an_intent_reaches_every_current_active_member_once(world: World) -> None:
    project = _project(world)
    m1, m2 = _member(world, project), _member(world, project)
    _member(world, project, status="DEACTIVATED")
    intent, workflow = _intent(world, project)
    first = _relay(world)
    assert first.intents >= 1 and _recipients(world, workflow) == {m1, m2}
    assert _dispatched(world, intent) == (True, 1, None)
    again = _relay(world)
    assert again.notifications == 0 and _recipients(world, workflow) == {
        m1,
        m2,
    }  # nothing delivered twice


def test_rel02_recipients_are_decided_at_delivery_time(world: World) -> None:
    project = _project(world)
    left, stays = _member(world, project), _member(world, project)
    _intent_id, workflow = _intent(world, project)
    with (
        world.root() as root
    ):  # one member leaves and another joins between the intent and the dispatch
        root.execute("DELETE FROM sbam.project_members WHERE user_id=%s", (left,))
    joined = _member(world, project)
    _relay(world)
    assert _recipients(world, workflow) == {stays, joined}


def test_rel03_a_crash_mid_dispatch_replays_to_exactly_one_notification_per_recipient(
    world: World,
) -> None:
    project = _project(world)
    members = {_member(world, project), _member(world, project)}
    intent, workflow = _intent(world, project)

    def crash(session: Any) -> None:
        dispatch(session, TENANT_A)
        raise RuntimeError("the relay died after the writes, before the commit")

    with pytest.raises(RuntimeError):
        run_private_relay(_sessions(world), TENANT_A, crash)
    assert _recipients(world, workflow) == set() and _dispatched(world, intent)[0] is False
    _relay(world)
    assert _recipients(world, workflow) == members and _dispatched(world, intent) == (True, 1, None)
    assert len(
        _rows(
            world,
            "SELECT 1 FROM sbam.notifications WHERE temporal_workflow_id=%s",
            export_workflow_id(workflow),
        )
    ) == len(members)


def test_rel04_unknown_types_are_left_alone_and_a_null_project_is_refused(world: World) -> None:
    project = _project(world)
    _member(world, project)
    unknown, w_unknown = _intent(world, project, kind="notification_intent.something_else")
    null_project, w_null = _intent(world, None)
    _relay(world)
    assert (
        _dispatched(world, unknown) == (False, 0, None) and _recipients(world, w_unknown) == set()
    )  # untouched
    closed = _dispatched(world, null_project)
    assert (
        closed[0] is True
        and closed[2].startswith("refused")
        and _recipients(world, w_null) == set()
    )


def test_rel05_the_relay_writes_only_notifications_and_delivery_state_and_cannot_rewrite_an_intent(
    world: World,
) -> None:
    project = _project(world)
    _member(world, project)
    intent, _run = _intent(world, project)
    seen: list[str] = []

    def spy(session: Any) -> Any:
        engine = session.get_bind()

        def record(
            conn: Any, cursor: Any, statement: str, params: Any, context: Any, many: Any
        ) -> None:
            seen.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        try:
            return dispatch(session, TENANT_A)
        finally:
            event.remove(engine, "before_cursor_execute", record)

    run_private_relay(_sessions(world), TENANT_A, spy)
    writes = [
        s.split()[2 if s.upper().startswith("INSERT") else 1]
        for s in seen
        if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    assert writes and {w.replace("sbam.", "").strip('"') for w in writes} <= {
        "notifications",
        "notification_outbox",
    }, writes

    def rewrite(session: Any) -> None:
        session.execute(
            text("UPDATE sbam.notification_outbox SET payload='{}'::json WHERE id=:i"),
            {"i": intent},
        )

    from sqlalchemy.exc import ProgrammingError

    for column in ("payload='{}'::json", "type='x'", "audit_id=audit_id", "tenant_id=tenant_id"):

        def rewrite_column(session: Any, assignment: str = column) -> None:
            session.execute(
                text(f"UPDATE sbam.notification_outbox SET {assignment} WHERE id=:i"),
                {"i": intent},
            )

        with pytest.raises(ProgrammingError):
            run_private_relay(_sessions(world), TENANT_A, rewrite_column)


def test_rel06_a_job_cannot_write_notifications_or_list_members_and_tenants_stay_apart(
    world: World,
) -> None:
    project = _project(world)
    _member(world, project)
    other_project = _project(world, TENANT_B)
    _member(world, other_project, TENANT_B)
    foreign, w_foreign = _intent(world, other_project, tenant=TENANT_B)
    _relay(world)  # tenant A's relay
    assert (
        _dispatched(world, foreign) == (False, 0, None) and _recipients(world, w_foreign) == set()
    )
    from sqlalchemy.exc import ProgrammingError

    job = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.JOB)
    try:
        with pytest.raises(ProgrammingError):
            job.execute(text("SELECT user_id FROM sbam.project_members"))
        job.rollback()
        with pytest.raises(ProgrammingError):
            job.execute(
                text(
                    "INSERT INTO sbam.notifications(id,tenant_id,user_id,type,title,body) VALUES(gen_random_uuid(),:t,gen_random_uuid(),'EXPORT_READY','x','y')"
                ),
                {"t": TENANT_A},
            )
    finally:
        job.rollback()
        job.close()


def _read(world: World, user: uuid.UUID) -> tuple[list[Any], int, Any]:
    """What the user's own read path returns now (list, unread count, get of the first id seen by root)."""
    from sbam_api.db.repository import TenantContext
    from sbam_api.notifications.repository import NotificationRepository

    ids = [r[0] for r in _rows(world, "SELECT id FROM sbam.notifications WHERE user_id=%s", user)]
    session = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.PRIVATE)
    try:
        repo = NotificationRepository(session, TenantContext(TENANT_A))
        listed = repo.page(user, unread_only=False, limit=50)
        got = [repo.get_for_user(user, i) for i in ids]
        return listed, repo.unread_count(user), got
    finally:
        session.rollback()
        session.close()


def test_rel07_authorization_is_reapplied_at_the_read_boundary_not_frozen_at_write(
    world: World,
) -> None:
    project = _project(world)
    removed_during, removed_after, stays = (_member(world, project) for _ in range(3))
    _intent_id, run = _intent(world, project)
    seen: list[str] = []

    def concurrent(session: Any) -> Any:
        engine = session.get_bind()

        def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
            seen.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        try:
            result = dispatch(session, TENANT_A)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        with world.root() as root:  # removed AFTER the snapshot, BEFORE the relay commits
            root.execute("DELETE FROM sbam.project_members WHERE user_id=%s", (removed_during,))
        return result

    run_private_relay(_sessions(world), TENANT_A, concurrent)
    # (a) the relay took no row lock on project_members (PRIVATE is SELECT-only there)
    assert not [
        s for s in seen if "project_members" in s and ("FOR SHARE" in s or "FOR UPDATE" in s)
    ]
    # (d) exactly-once, delivered to the snapshot's members
    assert _recipients(world, run) == {removed_during, removed_after, stays}
    # (b) the member removed concurrently sees nothing; (c) a current member still receives it
    assert (
        _read(world, removed_during)[0] == []
        and _read(world, removed_during)[1] == 0
        and all(g is None for g in _read(world, removed_during)[2])
    )
    listed, unread, got = _read(world, stays)
    assert len(listed) == 1 and unread == 1 and all(g is not None for g in got)
    # removed after commit (any former member): equally gone
    with world.root() as root:
        root.execute("DELETE FROM sbam.project_members WHERE user_id=%s", (removed_after,))
    assert _read(world, removed_after)[0] == [] and _read(world, removed_after)[1] == 0
    assert (
        len(
            _rows(
                world,
                "SELECT 1 FROM sbam.notifications WHERE temporal_workflow_id=%s",
                export_workflow_id(run),
            )
        )
        == 3
    )
    assert _dispatched(world, _intent_id) == (True, 1, None)
    # a deactivated reader loses it too
    with world.root() as root:
        root.execute("UPDATE sbam.users SET status='DEACTIVATED' WHERE id=%s", (stays,))
    assert _read(world, stays)[0] == []


def test_rel08_a_token_budget_alert_intent_notifies_the_fde_with_recomputed_copy(
    world: World,
) -> None:
    """A second kind on the same fan-out mechanism as export_ready (E10 backlog item 2): only
    bounded enum identifiers and counts crossed the outbox, so the relay -- not the job -- renders
    the title/body, exactly as the un-routed path already did."""
    project = _project(world)
    fde = _member(world, project)
    intent = _budget_intent(
        world, project, level="FIRST_ALERT", scope_kind="WORKFLOW", used=600, cap=1000, percent=60
    )
    _relay(world)
    assert _dispatched(world, intent) == (True, 1, None)
    rows = _notif_rows(world, fde)
    assert len(rows) == 1
    type_, _title, body = rows[0]
    assert type_ == "TOKEN_BUDGET_WARNING"
    assert "60%" in body and "600" in body and "1,000" in body and "workflow build" in body
    assert "stopped" not in body.lower()
    again = _relay(world)
    assert again.notifications == 0  # a repeat writes nothing


def test_rel09_a_stopped_level_budget_alert_reaches_the_admin_too_with_the_stop_action(
    world: World,
) -> None:
    # The world's tenant/admin tables outlive one test (same fixture, repeated runs), so recipients
    # are checked by user id, never by a raw count across the whole dispatch.
    project = _project(world)
    fde = _member(world, project)
    admin = _admin(world)
    intent = _budget_intent(
        world,
        project,
        level="STOPPED",
        scope_kind="SUB_SKILL",
        used=1000,
        cap=1000,
        percent=100,
        key=f"SUB_SKILL:STOPPED:{uuid.uuid4().hex[:8]}",
    )
    _relay(world)
    assert _dispatched(world, intent) == (True, 1, None)
    fde_type, _t1, fde_body = _notif_rows(world, fde)[0]
    admin_type, _t2, admin_body = _notif_rows(world, admin)[0]
    assert fde_type == admin_type == "TOKEN_BUDGET_LIMIT"
    assert "sub-skill build" in fde_body and "Raise the limit" in fde_body
    assert "Raise the limit" in admin_body


def test_rel10_a_budget_alert_with_an_unrecognized_level_is_refused_not_crashed(
    world: World,
) -> None:
    project = _project(world)
    _member(world, project)
    bad = _budget_intent(
        world,
        project,
        extra_override=(
            '{"key": "x", "level": "NOT_A_LEVEL", "scope_kind": "WORKFLOW", '
            '"used": 1, "cap": 2, "percent": 50}'
        ),
    )
    _relay(world)
    closed = _dispatched(world, bad)
    assert closed[0] is True and closed[2] is not None and closed[2].startswith("refused")
