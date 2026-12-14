# ruff: noqa: F811, E501
"""Document access links on the JOINED customer command (FDE role, tenant-context lease).

Minting a download link writes an audit row, so it is a command: a revoked session can no longer mint
one, and a revocation is atomic with the issue. An archived project can still be READ, so only the
assignment is re-verified (member FOR SHARE), not the archived state.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import threading
import time
import uuid
from typing import Any, cast

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.session_policy import SessionRole
from sbam_api.ingest import access
from sbam_api.ingest import joined as ingest_joined
from sbam_api.ingest.models import Document, DocumentVersion
from sbam_api.projects.joined import require_assigned_fde
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _runtime
from test_token_budget_joined_postgres import _project, _wait_for_lock_waiter
from test_workflows_joined_postgres import _enroll_fde, _fde_user, _new_fde

SIGNING_KEY = "k" * 40


def _app(world: World) -> FastAPI:
    return cast(FastAPI, world.gated.app)


@pytest.fixture
def joined(world: World) -> Any:
    time.sleep(1.2)  # a previous test's logout-all advanced the authentication horizon
    app = _app(world)
    app.state.settings.storage_signing_key = SecretStr(SIGNING_KEY)
    app.state.joined_commands = _runtime(world)
    yield world
    app.state.joined_commands = None


def _doc(world: World, pid: str, *, state: str = "PARSED", scan: str | None = "CLEAN") -> uuid.UUID:
    url = make_url(world.dsn).set(database=world.database, drivername="postgresql+psycopg")
    engine = create_engine(url.render_as_string(hide_password=False))
    with Session(engine) as s:
        document = Document(tenant_id=TENANT_A, project_id=uuid.UUID(pid), title="spec.pdf")
        s.add(document)
        s.flush()
        version = DocumentVersion(
            tenant_id=TENANT_A,
            project_id=uuid.UUID(pid),
            document_id=document.id,
            storage_key=f"{TENANT_A}/{pid}/uploads/" + "a" * 64,
            sha256="a" * 64,
            size=10,
            mime="application/pdf",
            scan_status=scan,
        )
        version.state = state
        s.add(version)
        s.commit()
        out = document.id
    engine.dispose()
    return out


def _access(world: World, token: str, pid: str, doc: uuid.UUID, key: str | None) -> Any:
    headers = {} if key is None else {"Idempotency-Key": key}
    return _gated(world, "GET", f"/projects/{pid}/documents/{doc}/access", token, headers=headers)


def _audit(world: World, action: str, correlation: str) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (action, correlation),
        )
        result = row.fetchone()
        assert result is not None and isinstance(result[0], int)
        return result[0]


def test_d01_default_off_then_joined_issue_audit_and_command_together(world: World) -> None:
    time.sleep(1.2)
    fde = _new_fde(world)
    pid = _project(world, "d01", assign=fde)
    doc = _doc(world, pid)
    token = _enroll_fde(world, fde, "d01f")
    app = _app(world)
    app.state.settings.storage_signing_key = SecretStr(SIGNING_KEY)
    app.state.joined_commands = None
    try:
        off = _access(world, token, pid, doc, None)
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        app.state.joined_commands = _runtime(world)
        key = "key-d01-0001"
        ok = _access(world, token, pid, doc, key)
        assert ok.status_code == 200, ok.text
        assert ok.json()["filename"] == "spec.pdf" and "sig=" in ok.json()["url"]
        assert _audit(world, "DOCUMENT_ACCESS_ISSUED", key) == 1  # business audit shares the id
        assert _audit(world, "DOCUMENT_ACCESS_ISSUE_COMMAND", key) == 1  # and the command's own row
        assert _access(world, token, pid, doc, key).status_code == 409  # replay: nothing repeated
        assert _audit(world, "DOCUMENT_ACCESS_ISSUED", key) == 1
    finally:
        app.state.joined_commands = None


def test_d02_precise_refusals_survive_the_joined_runner(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    stranger = _new_fde(world)
    pid = _project(world, "d02", assign=fde)
    token = _enroll_fde(world, fde, "d02f")
    pending = _doc(world, pid, state="SCANNING", scan=None)
    blocked = _access(world, token, pid, pending, "key-d02-0001")
    assert blocked.status_code == 409 and blocked.json()["code"] == "DOCUMENT_NOT_RELEASED"
    assert _access(world, token, pid, uuid.uuid4(), "key-d02-0002").status_code == 404
    released = _doc(world, pid)
    other = _enroll_fde(world, stranger, "d02s")
    assert _access(world, other, pid, released, "key-d02-0003").status_code == 404  # route
    with pytest.raises(ApiError) as refused:  # and the command's own in-transaction guard
        ingest_joined.issue_access_via_runtime(
            _runtime(world),
            _fde_user(stranger, "d02s"),
            uuid.UUID(pid),
            released,
            SIGNING_KEY,
            "op-d02-direct",
        )
    assert refused.value.status == 404
    with world.root() as root:  # an archived project can still be READ: the link is still issued
        root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (pid,))
    assert _access(world, token, pid, released, "key-d02-0004").status_code == 200


def test_d03_revocation_first_denies_and_mints_nothing(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "d03", assign=fde)
    doc = _doc(world, pid)
    token = _enroll_fde(world, fde, "d03f")
    assert _access(world, token, pid, doc, "key-d03-0001").status_code == 200
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    denied = _access(world, token, pid, doc, "key-d03-0002")
    assert denied.status_code == 401
    assert _audit(world, "DOCUMENT_ACCESS_ISSUED", "key-d03-0002") == 0  # no link, no audit row


def test_d04_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    joined: World,
) -> None:
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "d04", assign=fde)
    doc = _doc(world, pid)
    token = _enroll_fde(world, fde, "d04f")
    user = _fde_user(fde, "d04f")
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
        require_assigned_fde(session, user, uuid.UUID(pid))
        with operation_correlation("op-d04-aaaa"):
            return access.apply_issue_access(session, user, uuid.UUID(pid), doc, SIGNING_KEY)

    run_joined(
        _runtime(world),
        user,
        business,
        command="document_access_issue",
        payload=["d04"],
        key="op-d04-aaaa",
        role=SessionRole.FDE,
    )
    thread.join(60)
    assert _audit(world, "DOCUMENT_ACCESS_ISSUED", "op-d04-aaaa") == 1  # committed first
    assert done.get("status") == 204  # revocation completed only afterwards
    assert _access(world, token, pid, doc, "key-d04-late").status_code == 401
