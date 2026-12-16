"""Joined-command acceptance for notifications read_all/read_one: SessionRole.ANY accepts either
FDE or ADMIN, without forcing ADMIN's stronger assurance bar onto an FDE caller. Real PostgreSQL,
real central authority, real restricted COMMAND logins (Imbo #60208/#60245)."""

import time
import uuid
from datetime import UTC, datetime

import pytest
from joined_pg_harness import (
    World,
    _gated,
    _token,
    assert_command_evidence,
    fde_token,
    joined,
    key,
    revoke_all,
    scalar,
    seed_fde_project,
    world,
)
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.notifications import joined as notifications_joined
from test_db_routing_on_postgres import ADMIN_A, TENANT_A


def _notify(world: World, user_id: uuid.UUID, activity: str) -> uuid.UUID:
    nid = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.notifications(id,tenant_id,row_version,user_id,type,title,body,"
            "temporal_workflow_id,activity_id) VALUES(%s,%s,1,%s,'REMINDER','t','b','wf-1',%s)",
            (nid, TENANT_A, user_id, activity),
        )
    return nid


def _unread(world: World, user_id: uuid.UUID) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.notifications WHERE user_id=%s AND read_at IS NULL",
            (user_id,),
        )
        or 0
    )


def _command_rows(world: World, command: str) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s",
            (command.upper() + "_COMMAND",),
        )
        or 0
    )


def test_nr01_an_fde_only_user_can_mark_all_read(world: World) -> None:
    time.sleep(1.2)
    fde, _ = seed_fde_project(world, "nr01")
    token = fde_token(world, fde, "nr01")
    _notify(world, fde, "act-nr01a")
    _notify(world, fde, "act-nr01b")
    with joined(world):
        assert _gated(world, "GET", "/projects", token).status_code == 200  # enroll
        before = _command_rows(world, "notification_read_all")
        res = _gated(world, "POST", "/notifications/read-all", token)
        assert res.status_code == 204, res.text
        assert _unread(world, fde) == 0
        assert _command_rows(world, "notification_read_all") == before + 1


def test_nr02_an_admin_only_user_can_mark_one_read(world: World) -> None:
    time.sleep(1.2)
    token = _token(world, "nr02")
    nid = _notify(world, ADMIN_A, "act-nr02")
    with joined(world):
        assert _gated(world, "GET", "/admin/projects", token).status_code == 200  # enroll
        before = _command_rows(world, "notification_read_one")
        res = _gated(world, "POST", f"/notifications/{nid}/read", token)
        assert res.status_code == 204, res.text
        assert _unread(world, ADMIN_A) == 0
        assert _command_rows(world, "notification_read_one") == before + 1


def test_nr03_a_missing_notification_is_404_inside_the_business_step(world: World) -> None:
    time.sleep(1.2)
    fde, _ = seed_fde_project(world, "nr03")
    token = fde_token(world, fde, "nr03")
    with joined(world):
        assert _gated(world, "GET", "/projects", token).status_code == 200  # enroll
        res = _gated(world, "POST", f"/notifications/{uuid.uuid4()}/read", token)
        assert res.status_code == 404, res.text


def test_nr04_a_revoked_session_marks_nothing(world: World) -> None:
    time.sleep(1.2)
    fde, _ = seed_fde_project(world, "nr04")
    token = fde_token(world, fde, "nr04")
    _notify(world, fde, "act-nr04")
    with joined(world):
        assert _gated(world, "GET", "/projects", token).status_code == 200  # enroll
    revoke_all(world, token)
    with joined(world):
        res = _gated(world, "POST", "/notifications/read-all", token)
        assert res.status_code == 401, res.text
    assert _unread(world, fde) == 1


def test_nr05_the_exact_evidence_shape_matches_the_rest_of_the_joined_commands(
    world: World,
) -> None:
    """Direct function-level call (not HTTP: read_all/read_one take no Idempotency-Key, so an
    HTTP-observable op key doesn't exist by design) to prove the audit/journal shape this
    command leaves is identical to every other `run_joined` caller's."""
    time.sleep(1.2)
    fde, _ = seed_fde_project(world, "nr05")
    sid = "nr05"
    token = fde_token(world, fde, sid)
    with joined(world):
        assert _gated(world, "GET", "/projects", token).status_code == 200  # enroll
        user = CurrentUser(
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
        runtime = world.gated_app.state.joined_commands
        k = key("op-nr05")
        notifications_joined.read_all_via_runtime(runtime, user, k)
        assert_command_evidence(world, "notification_read_all", k)
        before = _command_rows(world, "notification_read_all")
        with pytest.raises(ApiError) as replayed:
            notifications_joined.read_all_via_runtime(
                runtime, user, k
            )  # same key: refused, not rerun
        assert replayed.value.status == 409
        assert _command_rows(world, "notification_read_all") == before  # no second audit row
