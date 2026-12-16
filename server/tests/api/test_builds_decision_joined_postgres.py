# ruff: noqa: E501, RUF059
"""COMMIT-FIRST IRREVERSIBLE-DECISION on real PostgreSQL: FDE accept / reject of a held ISATVON patch.

The decision commits atomically (audit + content + edit log + lease + journal) -> `retry` signalled outside the lock
on the SAME key -> never compensated; a signal that can't be confirmed is settled by asking the BUILD workflow
(`retry_keys`); the sweep re-sends the same key (bounded), then audits SIGNAL_ABANDONED, never rolling back.
"""

import asyncio
import copy
import uuid
from datetime import timedelta
from typing import Any

from joined_pg_harness import World, _gated, assert_command_evidence, joined, key, scalar, world
from sbam_api.audit.repository import record
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_contracts.build import BuildStage, SubSkillBuildStatus
from sbam_contracts.canonical import sha256_of
from sbam_contracts.runs import build_workflow_id
from sbam_contracts.state_machines import SubSkillState
from sbam_workers import mirror
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from temporalio.service import RPCError, RPCStatusCode
from test_isatvon_generate_joined_postgres import _seed
from test_isatvon_validate_api import MACRO, sample
from test_pipeline_start_joined_postgres import _owner_sessions

PATCHED = "9000ms timeout per validation cycle"


class FakeBuild:
    """The SubSkillBuild at WAIT_RETRY: records `retry` keys like `on_retry` (waiting + dedupe on key).
    deliver=False drops the signal silently; unreachable=True fails every call."""

    def __init__(
        self,
        pid: str,
        wf: uuid.UUID,
        sub: uuid.UUID,
        tenant: uuid.UUID,
        deliver: bool = True,
        unreachable: bool = False,
        signal_down: bool = False,
    ) -> None:
        self.pid, self.wf, self.sub, self.tenant = pid, wf, sub, tenant
        self.deliver, self.unreachable, self.signal_down = deliver, unreachable, signal_down
        self.keys: list[str] = []
        self.waiting = True
        self.sent: list[str] = []

    def status(self, tenant: uuid.UUID) -> SubSkillBuildStatus:
        return SubSkillBuildStatus(
            tenant_id=tenant, project_id=uuid.UUID(self.pid), workflow_id=self.wf, sub_skill_id=self.sub, build_no=1,
            state=SubSkillState.NEEDS_FDE_REVIEW, stage=BuildStage.WAIT_RETRY if self.waiting else BuildStage.AST_GATE,
            waiting_for_retry=self.waiting, retry_keys=list(self.keys),
        )  # fmt: skip

    def get_workflow_handle(self, id: str, **_: Any) -> "FakeBuild":
        self._id = id
        return self

    async def describe(self, **_: Any) -> None:
        if self.unreachable:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        if self._id != build_workflow_id(self.sub, 1):
            raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")

    async def query(self, name: str, **_: Any) -> SubSkillBuildStatus:
        if self.unreachable:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        return self.status(self.tenant)

    async def signal(self, name: str, payload: Any, **_: Any) -> None:
        if self.unreachable or self.signal_down:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        self.sent.append(payload.idempotency_key)
        if self.deliver and self.waiting and payload.idempotency_key not in self.keys:
            self.keys.append(payload.idempotency_key)
            self.waiting = False


def _held(world: World, name: str):  # type: ignore[no-untyped-def]
    """A NEEDS_FDE_REVIEW Sub-Skill with real ISATVON content and the corrector's held BEHAVIOUR patch."""
    fde, pid, token, wf, subs = _seed(world, name, sub_states=("NEEDS_FDE_REVIEW",))
    sub = subs[0]
    before = sample()
    after = copy.deepcopy(before)
    after["isatvon_definition"]["v_variables"]["budget_limit"] = PATCHED
    url = make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database)
    engine = create_engine(url.render_as_string(hide_password=False))
    tenant = uuid.UUID(
        str(scalar(world, "SELECT tenant_id FROM sbam.projects WHERE id=%s", (pid,)))
    )
    with Session(engine) as s:
        row = s.get(SubSkill, sub)
        assert row is not None
        row.isatvon = before
        row.skill_name = before.get("skill_metadata", {}).get("skill_name", row.skill_name)
        macro = s.get(MacroSkill, row.macro_skill_id)
        assert macro is not None
        macro.macro_category = MACRO
        row.content_sha256 = sha256_of(before).removeprefix("sha256:")
        record(
            s, tenant_id=tenant, actor_id="sbam-corrector", action="isatvon_corrected", entity_type="sub_skill",
            entity_id=str(sub), correlation_id="corr-1",
            before={"sub_skill": before, "isatvon_sha256": sha256_of(before["isatvon_definition"])},
            after={
                "sub_skill": after, "isatvon_sha256": sha256_of(after["isatvon_definition"]),
                "patch": [{"op": "replace", "path": "/isatvon_definition/v_variables/budget_limit", "value": PATCHED}],
                "patch_class": "BEHAVIOUR", "changed_paths": ["/isatvon_definition/v_variables/budget_limit"],
                "rationale": "r", "failed_gate": "run_sandbox_tests", "attempt": 1,
            },
        )  # fmt: skip
        s.commit()
        etag = f'"{row.content_sha256}"'
    engine.dispose()
    fake = FakeBuild(pid, wf, sub, tenant)
    world.gated_app.state.temporal = fake
    return pid, token, wf, sub, fake, etag


def _decide(
    world: World,
    token: str,
    pid: str,
    wf: uuid.UUID,
    sub: uuid.UUID,
    what: str,
    k: str,
    etag: str | None = None,
) -> Any:
    headers = {"Idempotency-Key": k}
    if etag:
        headers["If-Match"] = etag
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/sub-skills/{sub}/held-patch/{what}",
        token,
        json={},
        headers=headers,
    )


def _count(world: World, action: str, k: str) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND (idempotency_key=%s OR after->>'key'=%s)",
            (action, k, k),
        )
    )


def test_bd01_reject_commits_first_then_signals_on_the_same_key(world: World) -> None:
    pid, token, wf, sub, fake, _ = _held(world, "Bd01")
    with joined(world):
        k = key("op-bd01")
        assert _decide(world, token, pid, wf, sub, "reject", k).status_code == 202
    assert_command_evidence(world, "builds_patch_rejected", k)
    assert _count(world, "ISATVON_PATCH_REJECTED", k) == 1 and fake.keys == [k]


def test_bd02_accept_is_one_atomic_transaction(world: World) -> None:
    pid, token, wf, sub, fake, etag = _held(world, "Bd02")
    with joined(world):
        k = key("op-bd02")
        res = _decide(world, token, pid, wf, sub, "accept", k, etag)
        assert res.status_code == 202, res.json()
    assert_command_evidence(world, "builds_patch_accepted", k)
    assert PATCHED in str(
        scalar(world, "SELECT isatvon::text FROM sbam.sub_skills WHERE id=%s", (str(sub),))
    )
    assert _count(world, "ISATVON_PATCH_ACCEPTED", k) == 1
    assert (
        int(
            scalar(
                world,
                "SELECT count(*) FROM sbam.sub_skill_edits WHERE sub_skill_id=%s",
                (str(sub),),
            )
        )
        >= 1
    )
    assert fake.keys == [k]


def test_bd03_unreachable_signal_never_rolls_back_and_a_repress_dedups(world: World) -> None:
    pid, token, wf, sub, fake, etag = _held(world, "Bd03")
    fake.signal_down = True  # queries answer (the build waits) but the signal RPC fails
    with joined(world):
        k = key("op-bd03")
        assert _decide(world, token, pid, wf, sub, "accept", k, etag).status_code == 503
        assert _count(world, "ISATVON_PATCH_ACCEPTED", k) == 1  # committed, NOT compensated
        fake.signal_down = False
        res = _decide(
            world, token, pid, wf, sub, "accept", k
        )  # re-press, same key (the ETag moved on)
        assert res.status_code == 202, res.text
    assert _count(world, "ISATVON_PATCH_ACCEPTED", k) == 1 and fake.keys == [
        k
    ]  # one decision, one applied signal


def test_bd04_a_lost_signal_is_resent_on_the_same_key(world: World) -> None:
    pid, token, wf, sub, fake, _ = _held(world, "Bd04")
    fake.deliver = False
    with joined(world):
        k = key("op-bd04")
        assert _decide(world, token, pid, wf, sub, "reject", k).status_code == 202
    assert fake.keys == []
    fake.deliver = True
    mirror.configure(_owner_sessions(world))
    assert asyncio.run(mirror.resend_orphan_decisions(fake, older_than=timedelta(0))) >= 1
    assert fake.keys == [k] and fake.sent == [k, k]
    asyncio.run(
        mirror.resend_orphan_decisions(fake, older_than=timedelta(0))
    )  # applied => settled, no re-send
    assert fake.sent == [k, k] and _count(world, "PATCH_DECISION_SETTLED", k) == 1


def test_bd05_a_delivered_signal_is_never_resent_or_rolled_back(world: World) -> None:
    pid, token, wf, sub, fake, _ = _held(world, "Bd05")
    with joined(world):
        k = key("op-bd05")
        assert _decide(world, token, pid, wf, sub, "reject", k).status_code == 202
    mirror.configure(_owner_sessions(world))
    asyncio.run(mirror.resend_orphan_decisions(fake, older_than=timedelta(0)))
    assert fake.sent == [k] and _count(world, "ISATVON_PATCH_REJECTED", k) == 1
    assert _count(world, "SIGNAL_ABANDONED", k) == 0


def test_bd06_exhausted_resends_are_abandoned_without_rollback(world: World) -> None:
    pid, token, wf, sub, fake, _ = _held(world, "Bd06")
    fake.deliver = False
    with joined(world):
        k = key("op-bd06")
        assert _decide(world, token, pid, wf, sub, "reject", k).status_code == 202
    mirror.configure(_owner_sessions(world))
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(mirror.resend_orphan_decisions(fake, older_than=timedelta(0)))
    assert _count(world, "SIGNAL_ABANDONED", k) == 1
    assert _count(world, "ISATVON_PATCH_REJECTED", k) == 1  # the decision stands
