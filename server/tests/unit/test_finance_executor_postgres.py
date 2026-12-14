"""`SqlFinanceExecutor` / `financial_reservations.repositories.routines` against real PostgreSQL:
proves the wrapper plumbs parameters and rows correctly to/from `bam_finance.reserve_v1` /
`transition_v1` / `settle_v1`, and maps exactly ERRCODE 28000 to `FinanceRefused` (everything else
unchanged). The routines themselves are already proven by
`test_finance_reserve_authority_postgres.py` / `test_finance_terminal_settlement_postgres.py`; this
file is about the new wrapper, not the SQL.

RED candidate, not wired anywhere (see `finance_executor.py`'s own module docstring). Builds its
`sessionmaker` on the same superuser test engine the other finance PG-gate tests use (bypasses the
ACL — there are zero EXECUTE grantees by design; a real caller needs the LOGIN-group grant this
slice drafts but does not apply).
"""

import asyncio
import functools
import uuid
from collections.abc import Callable, Coroutine, Iterator
from decimal import Decimal
from typing import Any

import pytest
from sbam_api.accounting.repository import DispatchAuthorization, PriceCatalog
from sbam_api.audit.models import AuditLog
from sbam_api.financial_reservations.state_security_sql import state_ddl
from sbam_api.financial_reservations.terminal_admin import enroll
from sbam_api.llm_admission.policy_snapshot import CapPolicySnapshot, MonetaryProfile
from sbam_api.llm_admission.schema import (
    AccountAdmissionMode,
    AdmissionAttempt,
    AdmissionInvocation,
    AdmissionPolicySnapshot,
)
from sbam_api.metering.identity import Attribution
from sbam_api.metering.pricing import DispatchPriceBinding
from sbam_api.projects.models import Project
from sbam_contracts.budget import BudgetCaps
from sbam_contracts.state_machines import ProjectPipelineState
from sbam_workers.llm.admission_adapter import ProviderCompletion, SavedCompletion
from sbam_workers.llm.finance_executor import SqlFinanceExecutor
from sbam_workers.llm.finance_gateway import (
    FinanceRefused,
    PublishCall,
    ReserveCall,
    TransitionCall,
)
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_expense_ledger import ACCOUNT
from test_finance_terminal_settlement_postgres import CCY, admit_and_claim
from test_finance_terminal_settlement_postgres import engine as _reserve_settle_engine  # noqa: F401
from test_metering_ingestion import A
from test_metering_pricing import PRICE, WHEN
from test_terminal_finance_settlement_postgres import event, now

pytest_plugins = ("test_finance_terminal_settlement_postgres",)


@pytest.fixture
def engine(_reserve_settle_engine: Engine) -> Iterator[Engine]:  # noqa: F811
    """`reserve_v1`/`transition_v1`/`settle_v1` are already installed on `_reserve_settle_engine`
    (the upstream `engine` fixture); layer `state_v1` on top, same precondition as `settle_ddl`."""
    with _reserve_settle_engine.begin() as conn:
        for statement_ in state_ddl():
            conn.exec_driver_sql(statement_, execution_options={"no_parameters": True})
    yield _reserve_settle_engine


def sync(test: Callable[..., Coroutine[Any, Any, None]]) -> Callable[..., None]:
    """Unlike the fake-executor suite's own `sync`, these tests take the `engine` fixture, so this
    one forwards args/kwargs through to the coroutine instead of assuming there are none."""

    @functools.wraps(test)
    def run(*args: object, **kwargs: object) -> None:
        asyncio.run(test(*args, **kwargs))

    return run


def seed_dispatch(engine: Engine) -> uuid.UUID:
    """Just enough for `reserve_v1`'s own re-validation (`dispatch_price_bindings` by attempt_id):
    a project, an admission invocation/attempt and a captured dispatch/price binding. No claim, no
    reservation — the positive-reserve test calls that through the executor under test."""
    project, invocation, attempt_id, policy = (uuid.uuid4() for _ in range(4))
    hash_ = "sha256:" + "0" * 64
    binding = DispatchPriceBinding(PRICE.id, PRICE.fingerprint(), ACCOUNT, PRICE.model, WHEN)
    attribution = Attribution(A, project_id=project, attempt_id=attempt_id)
    with Session(engine) as s, s.begin():
        s.add(
            Project(
                id=project,
                tenant_id=A,
                name=str(project),
                status="ACTIVE",
                state=next(iter(ProjectPipelineState)).value,
                row_version=1,
            )
        )
        audit = uuid.uuid4()
        s.add(
            AuditLog(
                id=audit,
                tenant_id=None,
                actor_id="SYSTEM",
                action="ADMISSION_MODE_CHANGED",
                entity_type="account_admission_modes",
                entity_id=str(ACCOUNT),
                correlation_id="fixture",
            )
        )
        s.flush()
        instant = now()
        s.add(
            AccountAdmissionMode(
                financial_account_id=ACCOUNT,
                mode="FINANCIAL",
                generation=1,
                rollout_sha256=hash_,
                audit_id=audit,
                created_at=instant,
                changed_at=instant,
            )
        )
        snapshot = CapPolicySnapshot(
            A, project, None, 0, BudgetCaps(), MonetaryProfile("fixture/v1", None, None, None)
        )
        s.add(
            AdmissionPolicySnapshot(
                id=policy,
                tenant_id=A,
                project_id=project,
                row_version=1,
                cap_source_id=None,
                cap_source_version=0,
                fingerprint=snapshot.fingerprint(),
                policy_document=snapshot.document(),
                captured_at=instant,
            )
        )
    with Session(engine) as s:
        PriceCatalog(s).capture_dispatch(
            attempt_id, binding, lambda _: DispatchAuthorization(binding, attribution)
        )
        s.commit()
    with Session(engine) as s, s.begin():
        s.add(
            AdmissionInvocation(
                id=invocation,
                tenant_id=A,
                project_id=project,
                row_version=1,
                logical_command_key=hash_,
                call_slot="fixture",
                financial_account_id=ACCOUNT,
                backend="FINANCIAL",
                mode_generation=1,
                request_sha256=hash_,
                prompt_sha256=hash_,
                schema_sha256=hash_,
                routing_sha256=hash_,
                source_ref_sha256=hash_,
            )
        )
        s.flush()
        attempt = AdmissionAttempt(
            id=attempt_id,
            tenant_id=A,
            project_id=project,
            row_version=1,
            invocation_id=invocation,
            ordinal=1,
            policy_snapshot_id=policy,
            dispatch_id=attempt_id,
            request_sha256=hash_,
            authority_ref_sha256=hash_,
            original_fence_sha256=hash_,
            state="PREPARED",
            transition_version=1,
            prepared_at=instant,
            changed_at=instant,
        )
        s.add(attempt)
        s.flush()
        event(s, attempt, None)
    return attempt_id


@sync
async def test_fe_pg01_state_with_no_reservation_yet(engine: Engine) -> None:
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    state = await executor.state(ACCOUNT, CCY, uuid.uuid4())
    assert state.budget_revision == 1
    assert state.reservation_state is None and state.reservation_revision is None


@sync
async def test_fe_pg02_state_reads_a_real_claimed_reservation(engine: Engine) -> None:
    _dispatch_id, reservation_id, claim_id, _invocation = admit_and_claim(engine)
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    state = await executor.state(ACCOUNT, CCY, reservation_id)
    assert state.reservation_state == "CLAIMED"
    assert state.reservation_revision == 2
    assert state.claim_id == claim_id


@sync
async def test_fe_pg03_reserve_applies_through_the_wrapper(engine: Engine) -> None:
    dispatch_id = seed_dispatch(engine)
    reservation_id, operation_id = uuid.uuid4(), uuid.uuid4()
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    result = await executor.reserve(
        ReserveCall(ACCOUNT, CCY, reservation_id, dispatch_id, Decimal("3.00"), operation_id, 1)
    )
    assert (result.outcome, result.reservation_id, result.reservation_revision) == (
        "applied",
        reservation_id,
        1,
    )
    assert result.budget_revision == 2
    state = await executor.state(ACCOUNT, CCY, reservation_id)
    assert state.reservation_state == "HELD" and state.budget_revision == 2


@sync
async def test_fe_pg04_reserve_refuses_on_stale_revision(engine: Engine) -> None:
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    with pytest.raises(FinanceRefused):
        await executor.reserve(
            ReserveCall(
                ACCOUNT, CCY, uuid.uuid4(), uuid.uuid4(), Decimal("3.00"), uuid.uuid4(), 999
            )
        )


@sync
async def test_fe_pg05_transition_refuses_cancel_of_a_claimed_reservation(engine: Engine) -> None:
    """CANCEL is HELD-only (`transition_v1`): a CLAIMED reservation refuses, opaque 28000."""
    _dispatch_id, reservation_id, _claim_id, _invocation = admit_and_claim(engine)
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    with pytest.raises(FinanceRefused):
        await executor.transition(
            TransitionCall(ACCOUNT, CCY, reservation_id, uuid.uuid4(), 2, 3, "CANCEL", None)
        )


@sync
async def test_fe_pg06_publish_settles_through_the_wrapper(engine: Engine) -> None:
    _dispatch_id, reservation_id, claim_id, _invocation = admit_and_claim(engine)
    with Session(engine) as s, s.begin():
        enroll(
            s,
            ACCOUNT,
            uuid.uuid4(),
            key_version="fixture v1",
            by="test-operator",
            evidence_sha256="sha256:" + "e" * 64,
        )
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    completion = ProviderCompletion(SavedCompletion("ignored", "sha256:" + "f" * 64), None)
    result = await executor.publish(
        PublishCall(ACCOUNT, CCY, reservation_id, uuid.uuid4(), claim_id, "sha256:" + "f" * 64),
        completion,
    )
    assert (result.outcome, result.reservation_id, result.reservation_revision) == (
        "applied",
        reservation_id,
        3,
    )
    assert result.budget_revision == 4


@sync
async def test_fe_pg07_publish_refuses_without_enrollment(engine: Engine) -> None:
    _dispatch_id, reservation_id, claim_id, _invocation = admit_and_claim(engine)
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    with pytest.raises(FinanceRefused):
        await executor.publish(
            PublishCall(ACCOUNT, CCY, reservation_id, uuid.uuid4(), claim_id, "sha256:" + "f" * 64),
            ProviderCompletion(SavedCompletion("ignored", "sha256:" + "f" * 64), None),
        )


@sync
async def test_fe_pg08_saved_always_none_for_this_slice(engine: Engine) -> None:
    executor = SqlFinanceExecutor[str](sessionmaker(bind=engine))
    from sbam_api.llm_admission.finance_ports import DispatchRequest

    seed_dispatch(engine)  # unrelated to saved(); just a harmless, valid-shaped request below
    dispatch_id = uuid.uuid4()
    request = DispatchRequest(
        uuid.uuid4(),
        dispatch_id,
        "sha256:" + "a" * 64,
        1,
        Attribution(A, project_id=uuid.uuid4(), attempt_id=dispatch_id),
        DispatchPriceBinding(PRICE.id, PRICE.fingerprint(), ACCOUNT, PRICE.model, WHEN),
    )
    assert await executor.saved(request) is None
