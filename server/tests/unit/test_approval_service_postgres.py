# ruff: noqa: E501
"""Privileged-account approval intent/confirm on real PostgreSQL (candidate, not wired).

Invariants: only the keyed digest is stored (never the code); confirm revalidates the actor's CURRENT grant under the
row lock; three failures lock the INTENT, not the account; exactly one provisioning operation per approval even under
concurrent confirms; idempotent intent; no email/provider call outside the injected queue callback; every refusal
leaves the operation count at zero."""

import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from invitation_execution import NOW, World
from pydantic import SecretStr
from sbam_api.audit.models import AuditLog
from sbam_api.identity.approval_models import AccountApproval
from sbam_api.identity.approval_otp import ApprovalKeyring
from sbam_api.identity.approval_service import ApprovalActor, Outcome, confirm, request_intent
from sbam_api.identity.models import User
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_contracts.account_approval import PrivilegedAccountIntent
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
KEYS = ApprovalKeyring({1: b"\x01" * 32, 2: b"\x02" * 32}, active=1)


@pytest.fixture
def world(root_db: str, tmp_path: Path) -> Iterator[World]:
    migrate(root_db, "upgrade", "head")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    w = World(tmp_path / "unused.sqlite", engine=engine)
    with w.sessions() as s:
        s.execute(delete(ProvisioningOperation))
        s.commit()
    yield w
    engine.dispose()


def actor(w: World, session: str = "sid-1") -> ApprovalActor:
    return ApprovalActor(w.actor, str(w.actor), session, "admin@example.test", w.ctx.tenant_id)


def intent(w: World, email: str = "new.admin@example.test") -> PrivilegedAccountIntent:
    return PrivilegedAccountIntent(
        purpose="CREATE", target_email=email, target_role="sbam-admin", tenant_id=w.ctx.tenant_id
    )


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def __call__(self, approval: uuid.UUID, to: str, code: SecretStr, expires: Any) -> None:
        self.sent.append((to, code.get_secret_value()))


def issue(w: World, box: Mailbox, key: str = "idem-0001", who: ApprovalActor | None = None) -> Any:
    with w.sessions() as s:
        res = request_intent(
            s, who or actor(w), intent(w), KEYS, NOW, idempotency_key=key, send=box
        )
        s.commit()
    return res


def do_confirm(
    w: World, approval: uuid.UUID, code: str, *, when: Any = NOW, who: ApprovalActor | None = None
) -> Any:
    with w.sessions() as s:
        res = confirm(s, who or actor(w), approval, SecretStr(code), KEYS, when)
        s.commit()
    return res


def count(w: World, model: Any) -> int:
    with w.sessions() as s:
        return int(s.scalar(select(func.count()).select_from(model)) or 0)


def test_appr01_intent_stores_only_the_digest_queues_the_code_once_and_never_audits_it(
    world: World,
) -> None:
    box = Mailbox()
    res = issue(world, box)
    assert res.outcome is Outcome.ISSUED and box.sent == [("admin@example.test", box.sent[0][1])]
    code = box.sent[0][1]
    assert len(code) == 6 and code.isdigit()
    with world.sessions() as s:
        row = s.get(AccountApproval, res.approval_id)
        assert row is not None and code not in row.code_digest and len(row.code_digest) == 64
        assert (
            row.state == "PENDING"
            and row.attempts == 0
            and row.approval_email == "admin@example.test"
        )
        blob = " ".join(str(a.after) + str(a.action) for a in s.scalars(select(AuditLog)).all())
        assert code not in blob and "ACCOUNT_APPROVAL_REQUESTED" in blob
    assert count(world, ProvisioningOperation) == 0


def test_appr02_idempotent_request_replays_without_a_second_code_and_a_different_request_conflicts(
    world: World,
) -> None:
    box = Mailbox()
    first = issue(world, box)
    again = issue(world, box)
    assert (again.outcome, again.approval_id) == (Outcome.REPLAY, first.approval_id) and len(
        box.sent
    ) == 1
    with world.sessions() as s:
        other = request_intent(
            s,
            actor(world),
            intent(world, "someone.else@example.test"),
            KEYS,
            NOW,
            idempotency_key="idem-0001",
            send=box,
        )
        assert other.outcome is Outcome.CONFLICT
    assert count(world, AccountApproval) == 1


def test_appr03_correct_code_consumes_and_creates_exactly_one_operation(world: World) -> None:
    box = Mailbox()
    res = issue(world, box)
    done = do_confirm(world, res.approval_id, box.sent[0][1])
    assert done.outcome is Outcome.CONSUMED and done.operation_id is not None
    with world.sessions() as s:
        op = s.get(ProvisioningOperation, done.operation_id)
        assert op is not None and (op.source_kind, op.source_id, op.state, op.idp_subject) == (
            "APPROVAL",
            res.approval_id,
            "AWAITING_ACCEPTANCE",
            None,
        )
        assert op.request_snapshot["target_email"] == "new.admin@example.test"
    replay = do_confirm(world, res.approval_id, box.sent[0][1])
    assert replay.outcome is Outcome.CONSUMED and replay.operation_id is None  # no second effect
    assert count(world, ProvisioningOperation) == 1


def test_appr04_three_wrong_codes_lock_the_intent_not_the_account(world: World) -> None:
    box = Mailbox()
    res = issue(world, box)
    wrong = "000000" if box.sent[0][1] != "000000" else "111111"
    outcomes = [do_confirm(world, res.approval_id, wrong).outcome for _ in range(3)]
    assert outcomes == [Outcome.REJECTED, Outcome.REJECTED, Outcome.LOCKED]
    assert (
        do_confirm(world, res.approval_id, box.sent[0][1]).outcome is Outcome.LOCKED
    )  # even the right code is refused
    assert count(world, ProvisioningOperation) == 0
    with world.sessions() as s:
        user = s.get(User, world.actor)
        assert user is not None and user.status == "ACTIVE"  # the account is untouched
    again = issue(world, Mailbox(), key="idem-0002")  # the actor can ask for a new intent
    assert again.outcome is Outcome.ISSUED


def test_appr05_expired_intent_is_refused(world: World) -> None:
    box = Mailbox()
    res = issue(world, box)
    late = do_confirm(world, res.approval_id, box.sent[0][1], when=NOW + timedelta(minutes=6))
    assert late.outcome is Outcome.EXPIRED and count(world, ProvisioningOperation) == 0


def test_appr06_revoked_between_intent_and_confirm_consumes_nothing(world: World) -> None:
    box = Mailbox()
    res = issue(world, box)
    world.edit(
        User, world.actor, portal_roles=["sbam-fde"]
    )  # the admin role was revoked after the intent
    assert do_confirm(world, res.approval_id, box.sent[0][1]).outcome is Outcome.REFUSED
    world.edit(User, world.actor, portal_roles=["sbam-admin"], status="DEACTIVATED")
    assert do_confirm(world, res.approval_id, box.sent[0][1]).outcome is Outcome.REFUSED
    assert count(world, ProvisioningOperation) == 0
    with world.sessions() as s:
        row = s.get(AccountApproval, res.approval_id)
        assert row is not None and row.state == "PENDING" and row.attempts == 0


def test_appr07_another_session_or_mailbox_or_unknown_intent_is_concealed_and_uncharged(
    world: World,
) -> None:
    box = Mailbox()
    res = issue(world, box)
    code = box.sent[0][1]
    assert (
        do_confirm(world, res.approval_id, code, who=actor(world, "other-session")).outcome
        is Outcome.CONCEALED
    )
    assert do_confirm(world, uuid.uuid4(), code).outcome is Outcome.CONCEALED
    wrong_mailbox = ApprovalActor(
        world.actor, str(world.actor), "sid-1", "attacker@example.test", world.ctx.tenant_id
    )
    assert do_confirm(world, res.approval_id, code, who=wrong_mailbox).outcome is Outcome.CONCEALED
    with world.sessions() as s:
        row = s.get(AccountApproval, res.approval_id)
        assert row is not None and row.attempts == 0 and row.state == "PENDING"
    assert do_confirm(world, res.approval_id, code).outcome is Outcome.CONSUMED


def test_appr08_concurrent_confirms_of_one_intent_create_one_operation(world: World) -> None:
    box = Mailbox()
    res = issue(world, box)
    barrier, outcomes, errors = threading.Barrier(4), [], []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            outcomes.append(do_confirm(world, res.approval_id, box.sent[0][1]).operation_id)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert (
        len([o for o in outcomes if o is not None]) == 1
        and count(world, ProvisioningOperation) == 1
    )


def test_appr09_out_of_scope_intents_and_the_live_intent_cap_are_refused(world: World) -> None:
    box = Mailbox()
    with world.sessions() as s:
        other_tenant = PrivilegedAccountIntent(
            purpose="CREATE",
            target_email="x@example.test",
            target_role="sbam-admin",
            tenant_id=uuid.uuid4(),
        )
        assert (
            request_intent(
                s, actor(world), other_tenant, KEYS, NOW, idempotency_key="idem-x", send=box
            ).outcome
            is Outcome.REFUSED
        )
        super_admin = PrivilegedAccountIntent(
            purpose="CREATE", target_email="x@example.test", target_role="super-admin"
        )
        assert (
            request_intent(
                s, actor(world), super_admin, KEYS, NOW, idempotency_key="idem-y", send=box
            ).outcome
            is Outcome.REFUSED
        )
    assert [issue(world, box, key=f"idem-cap-{i}").outcome for i in range(4)] == [
        Outcome.ISSUED
    ] * 3 + [Outcome.CONFLICT]
    assert len(box.sent) == 3


def test_appr10_the_failure_budget_is_durable_per_actor_across_intents_and_sessions(
    world: World,
) -> None:
    wrong = "000000"
    intents = []
    for i in range(3):  # three intents, each driven to LOCKED: nine wrong codes in the window
        box = Mailbox()
        intents.append((issue(world, box, key=f"idem-b{i}").approval_id, box))
        for _ in range(3):
            assert do_confirm(
                world, intents[-1][0], wrong if intents[-1][1].sent[0][1] != wrong else "111111"
            ).outcome in (Outcome.REJECTED, Outcome.LOCKED)
    box = Mailbox()
    fresh = issue(
        world, box, key="idem-b3"
    )  # fewer than 6 intents: a fourth may still be issued...
    assert (
        fresh.outcome is Outcome.THROTTLED
    )  # ...but nine failures are spent, so the actor is throttled
    assert count(world, ProvisioningOperation) == 0 and box.sent == []
    other_session = actor(world, "sid-2")  # a new session does not reset the actor's budget
    with world.sessions() as s:
        res = request_intent(
            s, other_session, intent(world), KEYS, NOW, idempotency_key="idem-b4", send=box
        )
    assert res.outcome is Outcome.THROTTLED
    later = NOW + timedelta(hours=1, minutes=6)  # the window passes: the budget is available again
    with world.sessions() as s:
        res = request_intent(
            s, actor(world), intent(world), KEYS, later, idempotency_key="idem-b5", send=box
        )
        s.commit()
    assert res.outcome is Outcome.ISSUED


def test_appr11_a_pending_intent_cannot_be_confirmed_once_the_actors_budget_is_spent(
    world: World,
) -> None:
    box = Mailbox()
    live = issue(world, box, key="idem-live")  # issued while the budget is unspent
    for i in range(3):
        spent = Mailbox()
        res = issue(world, spent, key=f"idem-s{i}")
        for _ in range(3):
            do_confirm(
                world, res.approval_id, "999999" if spent.sent[0][1] != "999999" else "888888"
            )
    assert (
        do_confirm(world, live.approval_id, box.sent[0][1]).outcome is Outcome.THROTTLED
    )  # even the right code
    assert count(world, ProvisioningOperation) == 0


def test_appr12_the_hourly_intent_cap_bounds_guess_spreading(world: World) -> None:
    outcomes = []
    for i in range(8):
        box = Mailbox()
        res = issue(world, box, key=f"idem-c{i}")
        outcomes.append(res.outcome)
        if res.approval_id is not None and res.outcome is Outcome.ISSUED:
            do_confirm(world, res.approval_id, box.sent[0][1])  # consume it so it is not 'live'
    assert outcomes[:6] == [Outcome.ISSUED] * 6 and outcomes[6:] == [Outcome.THROTTLED] * 2


def test_appr13_confirm_issues_the_targets_own_mailbox_proof_invitation_exactly_once(
    world: World,
) -> None:
    from sbam_api.identity.approval_invitation import invitation_id_for
    from sbam_api.invitations.models import Invitation

    box = Mailbox()
    res = issue(world, box)
    with world.sessions() as s:
        before = s.scalar(select(func.count()).select_from(Invitation))
    assert before is not None
    done = do_confirm(world, res.approval_id, box.sent[0][1])
    assert done.outcome is Outcome.CONSUMED
    with world.sessions() as s:
        inv = s.get(Invitation, invitation_id_for(res.approval_id))
        assert inv is not None
        assert (inv.email, inv.roles, inv.membership, inv.state, inv.created_by) == (
            "new.admin@example.test",
            ["sbam-admin"],
            False,
            "PENDING",
            str(world.actor),
        )
        assert s.scalar(select(func.count()).select_from(Invitation)) == before + 1
    replay = do_confirm(world, res.approval_id, box.sent[0][1])
    assert replay.outcome is Outcome.CONSUMED and replay.operation_id is None
    with world.sessions() as s:
        assert (
            s.scalar(select(func.count()).select_from(Invitation)) == before + 1
        )  # a replay sends nothing new


def test_appr12_email_policy_refuses_an_ineligible_target_at_request_and_at_confirm(
    world: World,
) -> None:
    # at request: nothing issued, nothing mailed
    world.allow_only("elsewhere.example")
    box = Mailbox()
    assert issue(world, box).outcome is Outcome.REFUSED and box.sent == []
    assert count(world, AccountApproval) == 0
    # at confirm: issued while open, then the policy tightens: consumes nothing, charges nothing
    with world.sessions() as s:
        from sbam_api.email_policy.models import TenantEmailDomain, TenantEmailPolicy

        s.execute(delete(TenantEmailDomain))
        s.execute(delete(TenantEmailPolicy))
        s.commit()
    res = issue(world, box)
    assert res.outcome is Outcome.ISSUED
    world.allow_only("another.example")
    assert do_confirm(world, res.approval_id, box.sent[0][1]).outcome is Outcome.REFUSED
    assert count(world, ProvisioningOperation) == 0
    with world.sessions() as s:
        row = s.get(AccountApproval, res.approval_id)
        assert row is not None and row.state == "PENDING" and row.attempts == 0
