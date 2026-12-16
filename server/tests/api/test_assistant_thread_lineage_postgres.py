# ruff: noqa: E501
"""C4b assistant-thread lineage on the routing-ON world (real PRIVATE login): the owner/visibility CHECKs, and that
unassigning a member retires the thread's authority inside the database (FK `ON DELETE SET NULL`) with no privilege
beyond what the PRIVATE store already has. Migration 0111."""

import uuid
from typing import Any

import pytest
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_account_approval_joined_postgres import _rows
from test_db_routing_on_postgres import TENANT_A, World, world
from test_notification_relay_postgres import _member, _project


def _private(world: World) -> Any:
    return RoutedSessions(world.manager, mode=RoutingMode.ON).for_tenant(
        TENANT_A, PrincipalPurpose.PRIVATE
    )


def _thread(
    session: Any, project: uuid.UUID, user: uuid.UUID, membership: Any, **over: Any
) -> uuid.UUID:
    row = {
        "id": uuid.uuid4(),
        "t": TENANT_A,
        "p": project,
        "u": user,
        "o": over.get("owner", user),
        "v": over.get("visibility", "PRIVATE"),
        "m": membership,
    }
    session.execute(
        text(
            "INSERT INTO sbam.assistant_threads(id,tenant_id,project_id,user_id,owner_user_id,visibility,membership_id,messages,row_version) "
            "VALUES(:id,:t,:p,:u,:o,:v,:m,'[]'::jsonb,1)"
        ),
        row,
    )
    return uuid.UUID(str(row["id"]))


def _membership(world: World, project: uuid.UUID, user: uuid.UUID) -> uuid.UUID:
    return uuid.UUID(
        str(
            _rows(
                world,
                "SELECT id FROM sbam.project_members WHERE project_id=%s AND user_id=%s",
                project,
                user,
            )[0][0]
        )
    )


def test_lin01_the_private_login_writes_a_lineage_thread_and_unassigning_retires_it(
    world: World,
) -> None:
    project = _project(world)
    user = _member(world, project)
    member = _membership(world, project, user)
    session = _private(world)
    try:
        thread = _thread(session, project, user, member)
        session.commit()
    finally:
        session.close()
    assert _rows(
        world,
        "SELECT visibility, owner_user_id=user_id, membership_id=%s FROM sbam.assistant_threads WHERE id=%s",
        member,
        thread,
    ) == [("PRIVATE", True, True)]
    with (
        world.root() as root
    ):  # the unassignment (as the COMMAND path does it): a plain DELETE of the member row
        root.execute("DELETE FROM sbam.project_members WHERE id=%s", (member,))
    assert _rows(world, "SELECT membership_id FROM sbam.assistant_threads WHERE id=%s", thread) == [
        (None,)
    ]  # the thread survives, its authority does not


def test_lin02_a_thread_is_private_and_owned_by_its_user_in_the_database(world: World) -> None:
    project = _project(world)
    user, other = _member(world, project), _member(world, project)
    member = _membership(world, project, user)
    for over in ({"visibility": "PROJECT"}, {"visibility": "TENANT"}, {"owner": other}):
        session = _private(world)
        try:
            with pytest.raises(IntegrityError):
                _thread(session, project, user, member, **over)
        finally:
            session.rollback()
            session.close()


def test_lin03_the_private_login_can_rebind_a_stale_thread_to_the_current_assignment(
    world: World,
) -> None:
    project = _project(world)
    user = _member(world, project)
    old = _membership(world, project, user)
    session = _private(world)
    try:
        thread = _thread(session, project, user, old)
        session.commit()
    finally:
        session.close()
    with world.root() as root:
        root.execute("DELETE FROM sbam.project_members WHERE id=%s", (old,))
        root.execute(
            "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version) VALUES(gen_random_uuid(),%s,%s,%s,'FDE',1)",
            (TENANT_A, project, user),
        )
    new = _membership(world, project, user)
    session = _private(world)
    try:
        session.execute(
            text(
                "UPDATE sbam.assistant_threads SET membership_id=:m, messages='[]'::jsonb WHERE id=:i"
            ),
            {"m": new, "i": thread},
        )
        session.commit()
    finally:
        session.close()
    assert _rows(world, "SELECT membership_id FROM sbam.assistant_threads WHERE id=%s", thread) == [
        (new,)
    ]
