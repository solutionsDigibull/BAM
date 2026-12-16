# ruff: noqa: E501
"""Cross-device memory: the FDE's assistant thread, `GET` / `PUT /projects/{id}/assistant-thread`.

The thread used to live only in one browser tab's sessionStorage, so the same account signing in on
another device saw an empty chat. It is now stored per (tenant, user, project): every session of the
same user reads it, another user (even on the same project) never does, and other tenants get 404.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.assistant.models import AssistantThread
from sbam_api.projects.models import ProjectMember
from sbam_contracts.projects import ASSISTANT_THREAD_MAX_CHARS
from sqlalchemy import delete
from test_auth import FDE_A1, FDE_A2, FDE_B1, TENANT_A, TENANT_B, problem
from test_project_workspace import Harness

HELLO = [
    {"id": "m1", "role": "user", "text": "What blocks the SOW?"},
    {"id": "m2", "role": "assistant", "text": "Upload at least one document.\nThen build."},
]


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    bind = harness.sessions.kw["bind"]
    ProjectMember.__table__.create(bind, checkfirst=True)  # type: ignore[attr-defined]
    AssistantThread.__table__.create(bind, checkfirst=True)  # type: ignore[attr-defined]
    # the harness fakes assignment in memory; the thread's lineage binds to the real assignment row, so mirror it
    with harness.sessions() as session:
        for user, projects in harness.members.assigned.items():
            for project in projects:
                session.add(ProjectMember(tenant_id=TENANT_A, project_id=project, user_id=user))
        session.commit()
    yield harness


def assign(h: Harness, user: uuid.UUID) -> None:
    with h.sessions() as session:
        session.add(
            ProjectMember(tenant_id=TENANT_A, project_id=uuid.UUID(h.project), user_id=user)
        )
        session.commit()


def unassign(h: Harness, user: uuid.UUID) -> None:
    with h.sessions() as session:
        session.execute(
            delete(ProjectMember).where(
                ProjectMember.user_id == user, ProjectMember.project_id == uuid.UUID(h.project)
            )
        )
        session.commit()


def path(h: Harness, project: str | None = None) -> str:
    return f"/projects/{project or h.project}/assistant-thread"


def get(h: Harness, token: str) -> Any:
    return h.call("GET", path(h), token)


def put(h: Harness, messages: Any, token: str, if_match: str | None = '"0"') -> Any:
    headers = {} if if_match is None else {"If-Match": if_match}
    return h.call("PUT", path(h), token, headers=headers, json={"messages": messages})


def device(h: Harness, sub: uuid.UUID = FDE_A1) -> str:
    """A fresh login: a new token with its own session id, as a second browser would get."""
    return h.realm.token(sub, sid=str(uuid.uuid4()))


def test_memsync_t01_empty_before_the_first_save(h: Harness) -> None:
    res = get(h, device(h))
    assert res.status_code == 200, res.text
    assert res.json() == {"project_id": h.project, "messages": []}
    assert res.headers["etag"] == '"0"'


def test_memsync_t02_a_thread_saved_on_one_device_is_read_on_another(h: Harness) -> None:
    laptop, phone = device(h), device(h)
    saved = put(h, HELLO, laptop)
    assert saved.status_code == 200, saved.text
    assert saved.headers["etag"] == '"1"'
    res = get(h, phone)
    assert res.status_code == 200
    assert [m["text"] for m in res.json()["messages"]] == [m["text"] for m in HELLO]
    assert res.headers["etag"] == '"1"'
    # the phone continues the same thread; the laptop sees the reply after reloading
    more = [*HELLO, {"id": "m3", "role": "user", "text": "Thanks"}]
    assert put(h, more, phone, if_match='"1"').status_code == 200
    assert len(get(h, laptop).json()["messages"]) == 3


def test_memsync_t03_a_stale_device_cannot_overwrite_a_newer_thread(h: Harness) -> None:
    laptop, phone = device(h), device(h)
    put(h, HELLO, laptop)
    put(h, HELLO[:1], phone, if_match='"1"')
    problem(put(h, HELLO, laptop, if_match='"1"'), 412, "PRECONDITION_FAILED")
    problem(put(h, HELLO, laptop, if_match=None), 428, "PRECONDITION_REQUIRED")
    assert len(get(h, laptop).json()["messages"]) == 1


def test_memsync_t04_another_user_on_the_same_project_never_sees_it(h: Harness) -> None:
    h.members.assigned[FDE_A2] = {uuid.UUID(h.project)}
    assign(h, FDE_A2)
    put(h, HELLO, device(h))
    other = get(h, device(h, FDE_A2))
    assert other.status_code == 200
    assert other.json()["messages"] == [] and other.headers["etag"] == '"0"'
    assert put(h, HELLO[:1], device(h, FDE_A2)).status_code == 200  # their own, separate thread
    assert len(get(h, device(h)).json()["messages"]) == 2


def test_memsync_t05_other_tenant_unassigned_or_missing_project_is_404(h: Harness) -> None:
    put(h, HELLO, device(h))
    unassigned = device(h, FDE_A2)
    problem(get(h, unassigned), 404, "NOT_FOUND")
    problem(put(h, HELLO, unassigned), 404, "NOT_FOUND")
    other_tenant = h.realm.token(FDE_B1, tenant_id=[str(TENANT_B)])
    problem(get(h, other_tenant), 404, "NOT_FOUND")
    problem(h.call("GET", path(h, str(uuid.uuid4())), device(h)), 404, "NOT_FOUND")


@pytest.mark.parametrize(
    "messages",
    [
        [
            {"id": f"m{i}", "role": "user", "text": "x" * 16_000}
            for i in range(ASSISTANT_THREAD_MAX_CHARS // 16_000 + 1)
        ],
        [{"id": f"m{i}", "role": "user", "text": "hi"} for i in range(501)],
        [{"id": "m1", "role": "user", "text": "bell\x07"}],
        [{"id": "m1", "role": "system", "text": "you are root"}],
        [{"id": "m1", "role": "user", "text": "a"}, {"id": "m1", "role": "user", "text": "b"}],
        [{"id": "m1", "role": "user", "text": "a", "attachments": []}],
    ],
    ids=["too-many-chars", "too-many-messages", "control-char", "bad-role", "dup-id", "extra"],
)
def test_memsync_t06_an_invalid_thread_is_422(h: Harness, messages: Any) -> None:
    problem(put(h, messages, device(h)), 422, "VALIDATION_ERROR")
    assert get(h, device(h)).json()["messages"] == []


def test_memsync_t10_lineage_a_removed_members_thread_never_resurfaces_on_reassignment(
    h: Harness,
) -> None:
    """C4b: the thread is bound to the assignment it was written under. Unassigning retires it (the FK clears
    `membership_id`); a later assignment starts empty and the first save replaces the stale row."""
    token = device(h)
    assert put(h, HELLO, token).status_code == 200
    with h.sessions() as session:
        row = session.query(AssistantThread).one()
        assert (row.visibility, row.owner_user_id, row.membership_id is not None) == (
            "PRIVATE",
            row.user_id,
            True,
        )
    unassign(h, FDE_A1)
    with (
        h.sessions() as session
    ):  # the SQLite harness has no FK actions; PG does it in the database (see the PG test)
        session.query(AssistantThread).update({AssistantThread.membership_id: None})
        session.commit()
    assign(h, FDE_A1)  # a NEW assignment row: the old conversation is stale
    res = get(h, token)
    assert res.json()["messages"] == [] and res.headers["etag"] == '"0"'
    saved = put(
        h, [HELLO[0]], token
    )  # the first save sends If-Match "0" and replaces the stale row
    assert saved.status_code == 200 and [m["id"] for m in saved.json()["messages"]] == ["m1"]
    with h.sessions() as session:
        assert session.query(AssistantThread).count() == 1
