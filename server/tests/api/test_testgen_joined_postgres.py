# ruff: noqa: F811, E501, S608
"""Batch 5: the test-case writers (edit / add / delete a case of a Sub-Skill's dataset) through the
JOINED customer command, on real restricted COMMAND logins (FDE role, tenant-context lease).

Default OFF stays the guarded path. With `app.state.joined_commands` set, the FDE's assignment and
the project's active state are re-verified FOR SHARE in the command's own transaction; the Sub-Skill
row is locked FOR UPDATE, so two writers take turns and the loser's stale dataset hash is a precise
412. `rubric_grading` is read by the route and passed in. A locked (CERTIFIED) Sub-Skill is a
precise 423.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import threading
import time
import uuid
from typing import Any

import pytest
from pydantic import JsonValue
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.session_policy import SessionRole
from sbam_api.isatvon.models import SubSkill
from sbam_api.projects.joined import require_fde_active
from sbam_api.testgen import joined as tg_joined
from sbam_api.testgen import service
from sbam_api.testgen.models import CaseRow, DatasetRow
from sbam_api.testgen.service import mocks_hashes
from sbam_contracts.canonical import sha256_of
from sbam_contracts.testgen import (
    CaseBody,
    CaseKind,
    CasePut,
    ExpectedTerminal,
    dataset_sha256,
)
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    TENANT_A,
    World,
    _gated,
    world,
)
from test_isatvon_validate_api import sample
from test_joined_route_postgres import _runtime, _token
from test_token_budget_joined_postgres import _wait_for_lock_waiter
from test_workflows_joined_postgres import _enroll_fde, _fde_user, _new_fde

INPUT: dict[str, JsonValue] = {
    "mobile_number": "9999900000",
    "otp_payload": "123456",
    "device_fingerprint": "fp-1",
}
KINDS = (
    (CaseKind.PASS_FIRST, ExpectedTerminal.SUCCESS),
    (CaseKind.ESCALATION, ExpectedTerminal.ESCALATED),
    (CaseKind.NO_OP, ExpectedTerminal.NO_OP),
)


def _body(name: str, terminal: ExpectedTerminal) -> CaseBody:
    return CaseBody.model_validate({"name": name, "input": INPUT, "expected_terminal": terminal})


def _engine(world: World) -> Any:
    url = make_url(world.dsn).set(database=world.database, drivername="postgresql+psycopg")
    return create_engine(url.render_as_string(hide_password=False))


def _seed(world: World, tag: str, *, assign: uuid.UUID | None) -> dict[str, Any]:
    """A project (admin) with `assign` as its FDE, a Workflow, one VALID Sub-Skill and a 3-case
    dataset; returns ids and the dataset hash. Parent FKs of the seeded rows (sow_versions,
    macro_skills) are dropped in this disposable database: the writers never touch those parents."""
    admin = _token(world, "tg-admin-" + tag)
    made = _gated(
        world,
        "POST",
        "/admin/projects",
        admin,
        json={"name": "TG " + tag},
        headers={"Idempotency-Key": "key-tg-p-" + tag},
    )
    assert made.status_code == 201, made.text
    pid = uuid.UUID(made.json()["id"])
    if assign is not None:
        ok = _gated(
            world,
            "PUT",
            f"/admin/projects/{pid}/members",
            admin,
            json={"user_ids": [str(assign)]},
            headers={"Idempotency-Key": "key-tg-m-" + tag},
        )
        assert ok.status_code == 200, ok.text
    with world.root() as root:
        for table in ("workflows", "sub_skills", "test_datasets", "test_cases"):
            for (name,) in root.execute(
                f"SELECT c.conname FROM pg_constraint c WHERE c.conrelid='sbam.{table}'::regclass "
                "AND c.contype='f' AND c.confrelid::regclass::text IN "
                "('sbam.sow_versions','sbam.macro_skills','sbam.workflows','sbam.sub_skills',"
                "'sbam.test_datasets','sbam.users')"
            ).fetchall():
                root.execute(f'ALTER TABLE sbam.{table} DROP CONSTRAINT "{name}"')
        wid = uuid.uuid4()
        root.execute(
            "INSERT INTO sbam.workflows(id,tenant_id,project_id,sow_version_id,major,version,name,"
            "state,row_version,created_by) VALUES(%s,%s,%s,%s,1,'1.0.0','Ledger','ISATVON_REVIEW',1,'SYSTEM')",
            (wid, TENANT_A, pid, uuid.uuid4()),
        )
    isatvon = sample()
    engine = _engine(world)
    cases = [(kind, _body(f"case-{kind.value}", terminal)) for kind, terminal in KINDS]
    sha = dataset_sha256(cases, {}, mocks_hashes([]))
    with Session(engine) as s:
        sub = SubSkill(
            id=uuid.uuid4(),
            tenant_id=TENANT_A,
            project_id=pid,
            macro_skill_id=uuid.uuid4(),
            workflow_id=wid,
            skill_id=isatvon["skill_metadata"]["skill_id"],
            skill_name=isatvon["skill_metadata"]["skill_name"],
            order=1,
            isatvon=isatvon,
            isatvon_framework_version="1.4",
            sow_refs=["F-ACCESS-1"],
            validation_errors=[],
            content_sha256=sha256_of(isatvon).removeprefix("sha256:"),
        )
        sub.state = "VALID"
        s.add(sub)
        s.flush()
        dataset = DatasetRow(
            tenant_id=TENANT_A,
            project_id=pid,
            sub_skill_id=sub.id,
            version=1,
            files_keys=[],
            mocks_keys=[],
            sha256=sha,
            synthetic=True,
            edited_by_fde=False,
            generated_for="f" * 64,
        )
        s.add(dataset)
        s.flush()
        for kind, case in cases:
            s.add(
                CaseRow(
                    tenant_id=TENANT_A,
                    project_id=pid,
                    dataset_id=dataset.id,
                    name=case.name,
                    kind=kind.value,
                    input=case.input,
                    initial_state=[],
                    state_script=[],
                    expected_terminal=case.expected_terminal.value,
                    expected_output=None,
                    assertions=[],
                )
            )
        s.commit()
        sub_id = sub.id
    engine.dispose()
    return {"pid": pid, "wid": wid, "sub": sub_id, "sha": sha}


def _url(seed: dict[str, Any], suffix: str = "") -> str:
    return f"/projects/{seed['pid']}/workflows/{seed['wid']}/sub-skills/{seed['sub']}/tests{suffix}"


def _tests(world: World, token: str, seed: dict[str, Any]) -> Any:
    res = _gated(world, "GET", _url(seed), token)
    assert res.status_code == 200, res.text
    return res


def _case_id(world: World, token: str, seed: dict[str, Any], name: str) -> str:
    cases = _tests(world, token, seed).json()["dataset"]["cases"]
    return str(next(c["id"] for c in cases if c["name"] == name))


def _write(
    world: World,
    token: str,
    seed: dict[str, Any],
    method: str,
    suffix: str,
    sha: str | None,
    payload: Any = None,
    key: str | None = None,
) -> Any:
    headers: dict[str, str] = {}
    if sha is not None:
        headers["If-Match"] = f'"{sha}"'
    if key is not None:
        headers["Idempotency-Key"] = key
    return _gated(world, method, _url(seed, suffix), token, json=payload, headers=headers)


def _audit(world: World, action: str, correlation: str) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (action, correlation),
        ).fetchone()
        assert row is not None and isinstance(row[0], int)
        return row[0]


def _versions(world: World, seed: dict[str, Any]) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.test_datasets WHERE sub_skill_id=%s", (seed["sub"],)
        ).fetchone()
        assert row is not None and isinstance(row[0], int)
        return row[0]


@pytest.fixture
def joined(world: World) -> Any:
    time.sleep(1.2)  # a previous test's logout-all advanced the authentication horizon
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    yield world
    app.state.joined_commands = None


def test_g01_default_off_then_joined_edit_add_delete(world: World) -> None:
    time.sleep(1.2)
    fde = _new_fde(world)
    seed = _seed(world, "g01", assign=fde)
    app = world.gated_app
    app.state.joined_commands = None
    try:
        token = _enroll_fde(world, fde, "g01f")
        cid = _case_id(world, token, seed, "case-PASS_FIRST")
        changed = {**INPUT, "otp_payload": "654321"}
        off = _write(world, token, seed, "PUT", f"/cases/{cid}", seed["sha"], {"input": changed})
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        sha2 = off.headers["etag"].strip('"')
        assert sha2 != seed["sha"] and _versions(world, seed) == 2
        app.state.joined_commands = _runtime(world)
        key = "key-g01-edit"
        again = {**INPUT, "otp_payload": "111111"}
        cid = _case_id(world, token, seed, "case-PASS_FIRST")  # every version re-creates its cases
        ok = _write(world, token, seed, "PUT", f"/cases/{cid}", sha2, {"input": again}, key)
        assert ok.status_code == 200, ok.text
        sha3 = ok.headers["etag"].strip('"')
        assert sha3 != sha2 and _versions(world, seed) == 3
        assert _audit(world, "TEST_CASE_EDIT", key) == 1  # business audit shares the operation id
        assert _audit(world, "TEST_CASE_EDIT_COMMAND", key) == 1  # and the command's own audit row
        replay = _write(world, token, seed, "PUT", f"/cases/{cid}", sha2, {"input": again}, key)
        assert replay.status_code == 409 and _versions(world, seed) == 3  # nothing repeated
        no_etag = _write(
            world, token, seed, "PUT", f"/cases/{cid}", None, {"input": changed}, "key-g01-428"
        )
        assert no_etag.status_code == 428
        stale = _write(
            world, token, seed, "PUT", f"/cases/{cid}", sha2, {"input": changed}, "key-g01-412"
        )
        assert stale.status_code == 412  # a stale dataset hash: precise, not a 503
        cid = _case_id(world, token, seed, "case-PASS_FIRST")
        noop = _write(
            world, token, seed, "PUT", f"/cases/{cid}", sha3, {"input": again}, "key-g01-noop"
        )
        assert (
            noop.status_code == 200 and _versions(world, seed) == 3
        )  # nothing changed: no version
        added = _write(
            world,
            token,
            seed,
            "POST",
            "/cases",
            sha3,
            {"name": "extra", "input": INPUT, "expected_terminal": "SUCCESS"},
            "key-g01-add",
        )
        assert added.status_code == 201, added.text
        sha4 = added.headers["etag"].strip('"')
        assert _audit(world, "TEST_CASE_ADD", "key-g01-add") == 1 and _versions(world, seed) == 4
        extra = _case_id(world, token, seed, "extra")
        gone = _write(world, token, seed, "DELETE", f"/cases/{extra}", sha4, None, "key-g01-del")
        assert gone.status_code == 204, gone.text
        sha5 = gone.headers["etag"].strip('"')
        assert _audit(world, "TEST_CASE_DELETE", "key-g01-del") == 1
        cid = _case_id(world, token, seed, "case-PASS_FIRST")
        last = _write(world, token, seed, "DELETE", f"/cases/{cid}", sha5, None, "key-g01-min")
        assert last.status_code == 409 and last.json()["code"] == "MIN_TEST_CASES"  # precise
    finally:
        app.state.joined_commands = None


def test_g02_a_certified_sub_skill_is_a_precise_423(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    seed = _seed(world, "g02", assign=fde)
    token = _enroll_fde(world, fde, "g02f")
    cid = _case_id(world, token, seed, "case-PASS_FIRST")
    with world.root() as root:
        root.execute("UPDATE sbam.sub_skills SET state='CERTIFIED' WHERE id=%s", (seed["sub"],))
    res = _write(
        world, token, seed, "PUT", f"/cases/{cid}", seed["sha"], {"input": INPUT}, "key-g02-1"
    )
    assert res.status_code == 423, res.text
    assert _versions(world, seed) == 1


def test_g03_unassigned_and_archived_are_refused_in_the_commands_own_transaction(
    joined: World,
) -> None:
    world = joined
    fde = _new_fde(world)
    stranger = _new_fde(world)
    seed = _seed(world, "g03", assign=fde)
    other = _enroll_fde(world, stranger, "g03s")
    cid = _case_id(world, _enroll_fde(world, fde, "g03f"), seed, "case-PASS_FIRST")
    res = _write(
        world, other, seed, "PUT", f"/cases/{cid}", seed["sha"], {"input": INPUT}, "key-g03-1"
    )
    assert res.status_code == 404  # the route's guard
    with pytest.raises(ApiError) as refused:  # and the command's own re-verification
        tg_joined.edit_case_via_runtime(
            _runtime(world),
            _fde_user(stranger, "g03s"),
            seed["pid"],
            seed["wid"],
            seed["sub"],
            uuid.UUID(cid),
            CasePut(input=INPUT),
            f'"{seed["sha"]}"',
            False,
            "op-g03-direct",
        )
    assert refused.value.status == 404
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (seed["pid"],))
    with pytest.raises(ApiError) as archived:
        tg_joined.edit_case_via_runtime(
            _runtime(world),
            _fde_user(fde, "g03f"),
            seed["pid"],
            seed["wid"],
            seed["sub"],
            uuid.UUID(cid),
            CasePut(input={**INPUT, "otp_payload": "1"}),
            f'"{seed["sha"]}"',
            False,
            "op-g03-arch",
        )
    assert archived.value.status == 409  # PROJECT_ARCHIVED, never a write
    assert _versions(world, seed) == 1


def test_g04_concurrent_writers_serialise_and_the_loser_is_a_precise_412(joined: World) -> None:
    """A edits and is held before COMMIT with the Sub-Skill row locked; B (HTTP) edits with the same
    dataset hash and waits on that row lock; after A commits, B's hash is stale: 412, not a 503."""
    world = joined
    fde = _new_fde(world)
    seed = _seed(world, "g04", assign=fde)
    token_b = _enroll_fde(world, fde, "g04b")
    _enroll_fde(world, fde, "g04a")
    user_a = _fde_user(fde, "g04a")
    cid = _case_id(world, token_b, seed, "case-PASS_FIRST")
    loser: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: loser.__setitem__(
            "res",
            _write(
                world,
                token_b,
                seed,
                "PUT",
                f"/cases/{cid}",
                seed["sha"],
                {"input": {**INPUT, "otp_payload": "222222"}},
                "key-g04-b",
            ),
        )
    )

    def business(session: Any) -> Any:
        require_fde_active(session, user_a, seed["pid"])
        with operation_correlation("op-g04-a"):
            out = service.edit_case(
                session,
                user_a,
                seed["pid"],
                seed["wid"],
                seed["sub"],
                uuid.UUID(cid),
                CasePut(input={**INPUT, "otp_payload": "111111"}),
                f'"{seed["sha"]}"',
                False,
            )
        thread.start()
        _wait_for_lock_waiter(world)
        assert "res" not in loser
        return out

    got = run_joined(
        _runtime(world),
        user_a,
        business,
        command="test_case_edit",
        payload=["g04"],
        key="op-g04-a",
        role=SessionRole.FDE,
    )
    thread.join(60)
    assert got[1] != seed["sha"]  # A committed a new version
    assert loser["res"].status_code == 412, loser["res"].text
    assert _versions(world, seed) == 2
    assert _audit(world, "TEST_CASE_EDIT", "key-g04-b") == 0  # the loser's business wrote nothing
    assert _audit(world, "TEST_CASE_EDIT_COMMAND", "key-g04-b") == 1  # but its journal committed


def test_g05_revocation_first_denies_and_changes_nothing(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    seed = _seed(world, "g05", assign=fde)
    token = _enroll_fde(world, fde, "g05f")
    cid = _case_id(world, token, seed, "case-PASS_FIRST")
    ok = _write(
        world, token, seed, "PUT", f"/cases/{cid}", seed["sha"],
        {"input": {**INPUT, "otp_payload": "1"}}, "key-g05-0001",
    )  # fmt: skip
    assert ok.status_code == 200, ok.text  # an enrolled session's joined command succeeds
    sha2 = ok.headers["etag"].strip('"')
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    denied = _write(
        world, token, seed, "PUT", f"/cases/{cid}", sha2,
        {"input": {**INPUT, "otp_payload": "2"}}, "key-g05-0002",
    )  # fmt: skip
    assert denied.status_code == 401
    assert _audit(world, "TEST_CASE_EDIT", "key-g05-0002") == 0
    assert _versions(world, seed) == 2  # the revoked command changed nothing


def test_g06_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    joined: World,
) -> None:
    world = joined
    fde = _new_fde(world)
    seed = _seed(world, "g06", assign=fde)
    token = _enroll_fde(world, fde, "g06f")
    user = _fde_user(fde, "g06f")
    cid = _case_id(world, token, seed, "case-PASS_FIRST")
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
        require_fde_active(session, user, seed["pid"])
        with operation_correlation("op-g06-aaaa"):
            return service.edit_case(
                session,
                user,
                seed["pid"],
                seed["wid"],
                seed["sub"],
                uuid.UUID(cid),
                CasePut(input={**INPUT, "otp_payload": "333333"}),
                f'"{seed["sha"]}"',
                False,
            )

    run_joined(
        _runtime(world),
        user,
        business,
        command="test_case_edit",
        payload=["g06"],
        key="op-g06-aaaa",
        role=SessionRole.FDE,
    )
    thread.join(60)
    assert _versions(world, seed) == 2  # committed first
    assert done.get("status") == 204  # revocation completed only afterwards
    late = _write(
        world, token, seed, "PUT", f"/cases/{cid}", seed["sha"], {"input": INPUT}, "key-g06-late"
    )
    assert late.status_code == 401
