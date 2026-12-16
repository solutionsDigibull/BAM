# ruff: noqa: E501
"""Reusable harness for HTTP-level PostgreSQL acceptance of writers migrated to the joined command.

One place for: seeding an FDE + assigned project, minting FDE/ADMIN tokens, mounting the joined runtime on the
gated app for a block, and asserting the evidence every joined command must leave (the `<COMMAND>_COMMAND`
audit row and the `customer_session_operations` journal row). Domain test files only add their seed rows and
a table of (method, path, body) cases. Run one file fast with `scripts/ci/pg_one.sh <file>`; the gate
(`scripts/ci/pg_security_gate.sh`) picks files named `test_*postgres*.py` up automatically.
"""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, cast

from temporalio.client import Client
from test_db_routing_on_postgres import (
    ADMIN_A,
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _runtime, _token

__all__ = [
    "ADMIN_A",
    "TENANT_A",
    "World",
    "_gated",
    "_token",
    "as_temporal_client",
    "assert_command_evidence",
    "assert_no_command_evidence",
    "enroll",
    "fde_token",
    "joined",
    "key",
    "revoke_all",
    "scalar",
    "seed_fde_project",
    "world",
]


def seed_fde_project(w: World, name: str, *, assigned: bool = True) -> tuple[uuid.UUID, str]:
    """An active FDE user of tenant A and a project; the FDE is assigned to it unless `assigned=False`."""
    fde = uuid.uuid4()
    pid = str(uuid.uuid4())
    with w.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (fde, TENANT_A, str(fde)),
        )
        # UUIDv7-shaped ids are required by project_access; uuid7 is what the API itself mints
        from sbam_api.core.ids import uuid7

        pid = str(uuid7())
        root.execute(
            "INSERT INTO sbam.projects(id,tenant_id,name,status,state,row_version) VALUES(%s,%s,%s,'ACTIVE','IDLE',1)",
            (pid, TENANT_A, name),
        )
        if assigned:
            root.execute(
                "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version) "
                "VALUES(%s,%s,%s,%s,'FDE',1)",
                (uuid.uuid4(), TENANT_A, pid, fde),
            )
    return fde, pid


def as_temporal_client(fake: object) -> Client:
    """Narrow boundary for deterministic fakes passed to the real Temporal-facing sweeps."""
    return cast(Client, fake)


def fde_token(w: World, fde: uuid.UUID, sid: str) -> str:
    return w.realm.token(
        fde,
        tenant_id=[str(TENANT_A)],
        sid=sid,
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-fde",
        acr="1",
        email="f@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-fde"]},
    )


@contextmanager
def joined(w: World) -> Iterator[None]:
    """The joined runtime mounted on the gated app for the block (always reset)."""
    w.gated_app.state.joined_commands = _runtime(w)
    try:
        yield
    finally:
        w.gated_app.state.joined_commands = None


def enroll(w: World, token: str, path: str = "/projects") -> None:
    """First authenticated request: creates the central admission + lease for this token's session."""
    assert _gated(w, "GET", path, token).status_code == 200


def revoke_all(w: World, token: str) -> None:
    assert _gated(w, "POST", "/auth/logout-all", token).status_code == 204
    time.sleep(
        1.2
    )  # the authentication horizon advances to this second; later tokens must be newer


def key(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def scalar(w: World, sql: str, params: tuple[Any, ...] = ()) -> Any:
    with w.root() as root:
        row = root.execute(sql, params).fetchone()
    return None if row is None else row[0]


def assert_command_evidence(w: World, command: str, op_key: str) -> None:
    """A committed joined command leaves exactly one `<COMMAND>_COMMAND` audit row (correlation = the
    operation id) and one journal row whose fingerprint is 64 hex (never the raw one)."""
    assert (
        scalar(
            w,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (command.upper() + "_COMMAND", op_key),
        )
        == 1
    ), f"no {command.upper()}_COMMAND audit row for {op_key}"
    fp = scalar(
        w,
        "SELECT fingerprint FROM sbam.customer_session_operations WHERE operation_id=%s",
        (op_key,),
    )
    assert isinstance(fp, str) and len(fp) == 64, f"no journal row for {op_key}"


def assert_no_command_evidence(w: World, command: str, op_key: str) -> None:
    assert (
        scalar(
            w,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (command.upper() + "_COMMAND", op_key),
        )
        == 0
    )
