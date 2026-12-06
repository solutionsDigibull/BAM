"""Positive settlement on owned canonical PG; synthetic verifier, never source finality proof."""

import os
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest
import test_terminal_finance_postgres as structural
from psycopg import sql
from sbam_api.accounting.expenses import ExpenseKind
from sbam_api.accounting.ledger.models import ExpensePosting
from sbam_api.accounting.repository import DispatchAuthorization, PriceCatalog
from sbam_api.audit.models import AuditLog
from sbam_api.financial_reservations.exposure import BudgetSnapshot, HoldState, Reservation
from sbam_api.financial_reservations.models import FinancialBudget, FinancialReservation
from sbam_api.financial_reservations.repository import FinancialExposureRepository
from sbam_api.financial_reservations.terminal_models import (
    FinancialResolutionAttempt,
    FinancialResolutionEffect,
    FinancialTerminalResolution,
    FinancialVerifierEnrollment,
)
from sbam_api.llm_admission.finance_ports import (
    AttemptClosure,
    Attestation,
    Capability,
    DispatchRequest,
    InvocationAttempt,
    InvocationReconciliation,
    RetainedEffect,
    TerminalCertificate,
    TerminalRequest,
    TerminalStatus,
    VerifierEnrollment,
    plan_resolution,
)
from sbam_api.llm_admission.policy_snapshot import CapPolicySnapshot, MonetaryProfile
from sbam_api.llm_admission.schema import (
    AccountAdmissionMode,
    AdmissionAttempt,
    AdmissionAttemptEvent,
    AdmissionInvocation,
    AdmissionPolicySnapshot,
)
from sbam_api.metering.identity import Attribution
from sbam_api.metering.pricing import DispatchPriceBinding
from sbam_api.projects.models import Project
from sbam_contracts.budget import BudgetCaps
from sbam_contracts.state_machines import ProjectPipelineState
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_consumer_inbox_postgres import migrate
from test_expense_ledger import ACCOUNT, FACT, ingest, statement, submit
from test_financial_reservation_repository import BUDGET, HASH, seed_budget
from test_metering_ingestion import A
from test_metering_pricing import PRICE, WHEN

SOCKET = "/tmp/bam-terminal-9adc59-socket"  # noqa: S108 - unique owned fixture selector


@pytest.fixture(scope="module")
def settlement_template() -> Iterator[tuple[str, str]]:
    dsn = os.environ.get("BAM_TERMINAL_TEST_DSN")
    if dsn is None:
        pytest.skip("explicit independently owned terminal PostgreSQL fixture required")
    url = make_url(dsn)
    if (
        url.username != "harness_owner"
        or url.database != "terminal_control"
        or url.host is not None
        or url.query != {"host": SOCKET}
    ):
        pytest.fail("only the independently owned terminal fixture is accepted")
    name = "terminal_template_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute("SELECT current_setting('bam.terminal_fixture',true)").fetchone() == (
            "owned-9adc59",
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        template = url.set(database=name).render_as_string(hide_password=False)
        migrate(template, "upgrade", "0092_user_sessions")
        yield dsn, name
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def settlement_db(settlement_template: tuple[str, str]) -> Iterator[str]:
    dsn, template = settlement_template
    name = "terminal_case_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template)
            )
        )
    try:
        yield make_url(dsn).set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def now() -> datetime:
    return datetime.now(UTC)


def event(session: Session, attempt: AdmissionAttempt, prior: str | None) -> None:
    session.add(
        AdmissionAttemptEvent(
            id=uuid.uuid4(),
            tenant_id=A,
            project_id=attempt.project_id,
            row_version=1,
            attempt_id=attempt.id,
            sequence=attempt.transition_version,
            operation_id=uuid.uuid4(),
            attempt_version=attempt.transition_version,
            prior_state=prior,
            next_state=attempt.state,
            fingerprint=HASH,
            evidence_sha256=HASH,
            quality="REPORTED",
            recorded_at=now(),
        )
    )
    session.flush()


@pytest.fixture
def settlement_engine(settlement_db: str) -> Iterator[Engine]:
    migrate(settlement_db, "upgrade", "head")
    engine = create_engine(
        settlement_db.replace("postgresql://", "postgresql+psycopg://", 1),
        poolclass=NullPool,
        hide_parameters=True,
    )
    try:
        seed_budget(engine)
        yield engine
    finally:
        engine.dispose()


def prepare_claim(engine: Engine) -> tuple[DispatchRequest, uuid.UUID]:
    project, invocation, attempt_id, policy, hold, claim = (uuid.uuid4() for _ in range(6))
    binding = DispatchPriceBinding(PRICE.id, PRICE.fingerprint(), ACCOUNT, PRICE.model, WHEN)
    attribution = Attribution(A, project_id=project, attempt_id=attempt_id)
    request = DispatchRequest(invocation, attempt_id, HASH, 1, attribution, binding)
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
                rollout_sha256=HASH,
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
        s.flush()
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
                logical_command_key=HASH,
                call_slot="fixture",
                financial_account_id=ACCOUNT,
                backend="FINANCIAL",
                mode_generation=1,
                request_sha256=HASH,
                prompt_sha256=HASH,
                schema_sha256=HASH,
                routing_sha256=HASH,
                source_ref_sha256=HASH,
            )
        )
        s.flush()
        instant = now()
        attempt = AdmissionAttempt(
            id=attempt_id,
            tenant_id=A,
            project_id=project,
            row_version=1,
            invocation_id=invocation,
            ordinal=1,
            policy_snapshot_id=policy,
            dispatch_id=attempt_id,
            request_sha256=HASH,
            authority_ref_sha256=HASH,
            original_fence_sha256=HASH,
            state="PREPARED",
            transition_version=1,
            prepared_at=instant,
            changed_at=instant,
        )
        s.add(attempt)
        s.flush()
        event(s, attempt, None)
    with Session(engine) as s, s.begin():
        repo = FinancialExposureRepository(s, clock=now)
        repo.acquire(ACCOUNT, "USD")
        repo.reserve(hold, attempt_id, Decimal(3), operation_id=uuid.uuid4(), expected_revision=1)
        loaded = s.get(AdmissionAttempt, attempt_id)
        assert loaded is not None
        attempt = loaded
        attempt.state = "ADMITTED"
        attempt.transition_version = 2
        attempt.financial_reservation_id = hold
        attempt.admitted_at = now()
        attempt.changed_at = attempt.admitted_at
        s.flush()
        event(s, attempt, "PREPARED")
    with Session(engine) as s, s.begin():
        repo = FinancialExposureRepository(s, clock=now)
        repo.acquire(ACCOUNT, "USD")
        repo.transition(
            hold,
            operation_id=uuid.uuid4(),
            expected_revision=1,
            expected_budget_revision=2,
            kind="CLAIM",
            claim_id=claim,
        )
        loaded = s.get(AdmissionAttempt, attempt_id)
        assert loaded is not None
        attempt = loaded
        attempt.state = "CLAIMED"
        attempt.transition_version = 3
        attempt.claim_id = claim
        attempt.claimed_at = now()
        attempt.changed_at = attempt.claimed_at
        s.flush()
        event(s, attempt, "ADMITTED")
    return request, hold


def stage_resolution(
    session: Session,
    request: DispatchRequest,
    hold_id: uuid.UUID,
    effects: tuple[RetainedEffect, ...] = (),
    lifetime: timedelta = timedelta(seconds=60),
) -> uuid.UUID:
    authority, audit, resolution, operation = (uuid.uuid4() for _ in range(4))
    instant = now()
    session.add(
        AuditLog(
            id=audit,
            tenant_id=None,
            actor_id="SYSTEM",
            action="FINANCE_VERIFIER_ENROLLED",
            entity_type="financial_verifier_enrollments",
            entity_id=str(authority) + ":1",
            correlation_id="fixture",
        )
    )
    session.flush()
    session.add(
        FinancialVerifierEnrollment(
            authority_id=authority,
            generation=1,
            financial_account_id=ACCOUNT,
            verifier_kind="SYNTHETIC_ONLY",
            key_version="fixture v1",
            can_bound=False,
            can_terminal=True,
            valid_from=instant - timedelta(seconds=1),
            valid_until=instant + timedelta(minutes=5),
            evidence_sha256=HASH,
            audit_id=audit,
        )
    )
    session.flush()
    budget = session.get(FinancialBudget, BUDGET, populate_existing=True)
    row = session.get(FinancialReservation, hold_id, populate_existing=True)
    assert budget is not None and row is not None
    hold = Reservation(
        row.id,
        budget.id,
        ACCOUNT,
        row.dispatch_id,
        request.attribution,
        "USD",
        row.amount,
        request.price.price_fingerprint,
        budget.policy_sha256,
        HoldState(row.state),
        row.revision,
        row.admitted_at,
        row.changed_at,
        row.claim_id,
    )
    actual = sum((e.statement.target_amount for e in effects), Decimal(0))
    closure = AttemptClosure.VERIFIED_ZERO if actual == 0 else AttemptClosure.VERIFIED_FINAL
    status = TerminalStatus.VERIFIED_ZERO if actual == 0 else TerminalStatus.FINALIZED
    census = InvocationReconciliation(
        request.invocation_id,
        (
            InvocationAttempt(
                request.dispatch_id,
                1,
                3,
                request.request_sha256,
                closure,
                hold.reservation_id,
                hold.revision,
                hold.claim_id,
                HASH,
            ),
        ),
        1,
    )
    terminal = TerminalRequest(request, hold, effects, HASH, census)
    certificate = TerminalCertificate(
        Attestation(
            authority,
            1,
            "fixture v1",
            terminal.fingerprint(),
            HASH,
            instant,
            instant + lifetime,
        ),
        status,
        actual,
    )
    enrollment = VerifierEnrollment(
        authority,
        ACCOUNT,
        1,
        "fixture v1",
        frozenset({Capability.TERMINAL}),
        instant - timedelta(seconds=1),
        instant + timedelta(minutes=5),
    )
    state = BudgetSnapshot(
        budget.id,
        ACCOUNT,
        "USD",
        budget.cap,
        budget.net_expense,
        budget.held,
        budget.policy_sha256,
        budget.revision,
        True,
    )
    plan = plan_resolution(
        terminal,
        certificate,
        enrollment,
        state,
        expected_budget_revision=budget.revision,
        expected_reservation_revision=hold.revision,
        now=now(),
    )
    session.add(
        FinancialTerminalResolution(
            id=resolution,
            financial_account_id=ACCOUNT,
            budget_id=budget.id,
            reservation_id=hold.reservation_id,
            dispatch_id=request.dispatch_id,
            invocation_id=request.invocation_id,
            expected_reservation_state=hold.state.value,
            dispatch_fingerprint=request.fingerprint(),
            expected_reservation_revision=hold.revision,
            expected_budget_revision=budget.revision,
            claim_id=hold.claim_id,
            operation_id=operation,
            authority_id=authority,
            enrollment_generation=1,
            key_version="fixture v1",
            status=status.value,
            actual_total=actual,
            request_fingerprint=terminal.fingerprint(),
            terminal_fingerprint=plan.terminal_fingerprint,
            evidence_sha256=HASH,
            reconciliation_sha256=HASH,
            census_sha256=census.fingerprint(),
            census_count=1,
            verified_at=instant,
            valid_until=certificate.attestation.valid_until,
            recorded_at=now(),
        )
    )
    session.flush()
    session.add(
        FinancialResolutionAttempt(
            resolution_id=resolution,
            attempt_id=request.dispatch_id,
            ordinal=1,
            attempt_revision=3,
            request_sha256=request.request_sha256,
            reservation_id=hold.reservation_id,
            reservation_revision=hold.revision,
            claim_id=hold.claim_id,
            closure=closure.value,
            reconciliation_sha256=HASH,
        )
    )
    session.flush()
    for effect in effects:
        posting = session.get(ExpensePosting, effect.posting_id)
        assert posting is not None
        session.add(
            FinancialResolutionEffect(
                resolution_id=resolution,
                economic_event_id=posting.event_id,
                posting_id=posting.id,
                sequence=posting.sequence,
                statement_fingerprint=effect.statement.fingerprint(),
                target_amount=posting.target_amount,
            )
        )
    session.flush()
    return resolution


def test_terminal_settlement_pg01_explicit_zero_has_one_resolved_claim_audit_outbox(
    settlement_engine: Engine,
) -> None:
    engine = settlement_engine
    request, hold = prepare_claim(engine)
    with Session(engine) as s, s.begin():
        resolution = stage_resolution(s, request, hold)
        assert (
            s.scalar(text("SELECT bam_finance.apply_terminal_v1(:id)"), {"id": resolution})
            == resolution
        )
    with Session(engine) as s:
        assert s.execute(
            text("SELECT state,claim_id IS NOT NULL,revision FROM sbam.financial_reservations")
        ).one() == ("RESOLVED", True, 3)
        assert s.execute(
            text("SELECT held,net_expense,revision FROM sbam.financial_budgets")
        ).one() == (0, 0, 4)
        assert (
            s.scalar(text("SELECT count(*) FROM sbam.financial_budget_events WHERE kind='RESOLVE'"))
            == 1
        )
        assert s.scalar(text("SELECT count(*) FROM sbam.financial_resolution_outbox")) == 1
        assert (
            s.scalar(text("SELECT count(*) FROM sbam.audit_log WHERE action='FINANCIAL_RESOLVED'"))
            == 1
        )
    with Session(engine) as s, s.begin():
        assert (
            s.scalar(text("SELECT bam_finance.apply_terminal_v1(:id)"), {"id": resolution})
            == resolution
        )
    with Session(engine) as s:
        assert (
            s.scalar(text("SELECT count(*) FROM sbam.financial_budget_events WHERE kind='RESOLVE'"))
            == 1
        )


def test_terminal_settlement_pg02_receipt_without_effect_cannot_commit(
    settlement_engine: Engine,
) -> None:
    from sqlalchemy.exc import DBAPIError

    request, hold = prepare_claim(settlement_engine)
    with pytest.raises(DBAPIError), Session(settlement_engine) as s, s.begin():
        stage_resolution(s, request, hold)
    with Session(settlement_engine) as s:
        assert s.scalar(select(FinancialReservation.state)) == "CLAIMED"
        assert s.scalar(select(FinancialBudget.held)) == 3
        assert s.scalar(text("SELECT count(*) FROM sbam.financial_terminal_resolutions")) == 0


def test_terminal_settlement_pg03_root_rollback_retains_liability(
    settlement_engine: Engine,
) -> None:
    request, hold = prepare_claim(settlement_engine)
    with Session(settlement_engine) as s:
        s.begin()
        resolution = stage_resolution(s, request, hold)
        s.execute(text("SELECT bam_finance.apply_terminal_v1(:id)"), {"id": resolution})
        s.rollback()
    with Session(settlement_engine) as s:
        assert s.scalar(select(FinancialReservation.state)) == "CLAIMED"
        assert s.scalar(select(FinancialBudget.held)) == 3
        assert s.scalar(text("SELECT count(*) FROM sbam.financial_terminal_resolutions")) == 0


def unknown_sibling(engine: Engine, request: DispatchRequest) -> None:
    sibling = uuid.uuid4()
    with Session(engine) as s:
        PriceCatalog(s).capture_dispatch(
            sibling,
            request.price,
            lambda _: DispatchAuthorization(
                request.price,
                Attribution(A, project_id=request.attribution.project_id, attempt_id=sibling),
            ),
        )
        s.commit()
    with Session(engine) as s, s.begin():
        first = s.get(AdmissionAttempt, request.dispatch_id)
        assert first is not None
        instant = now()
        attempt = AdmissionAttempt(
            id=sibling,
            tenant_id=A,
            project_id=first.project_id,
            row_version=1,
            invocation_id=request.invocation_id,
            ordinal=2,
            policy_snapshot_id=first.policy_snapshot_id,
            dispatch_id=sibling,
            request_sha256=HASH,
            authority_ref_sha256=HASH,
            original_fence_sha256=HASH,
            state="PREPARED",
            transition_version=1,
            prepared_at=instant,
            changed_at=instant,
        )
        s.add(attempt)
        s.flush()
        event(s, attempt, None)


def test_terminal_settlement_pg04_omitted_unresolved_sibling_never_releases(
    settlement_engine: Engine,
) -> None:
    from sqlalchemy.exc import DBAPIError

    request, hold = prepare_claim(settlement_engine)
    unknown_sibling(settlement_engine, request)
    with pytest.raises(DBAPIError, match="census"), Session(settlement_engine) as s, s.begin():
        resolution = stage_resolution(s, request, hold)
        s.execute(text("SELECT bam_finance.apply_terminal_v1(:id)"), {"id": resolution})
    with Session(settlement_engine) as s:
        assert s.scalar(select(FinancialReservation.state)) == "CLAIMED"
        assert s.scalar(select(FinancialBudget.held)) == 3
        assert s.scalar(text("SELECT count(*) FROM sbam.financial_terminal_resolutions")) == 0


def test_terminal_settlement_pg05_missing_phase_cannot_bypass_validation(
    settlement_engine: Engine,
) -> None:
    from sqlalchemy.exc import DBAPIError

    request, hold = prepare_claim(settlement_engine)
    with (
        pytest.raises(DBAPIError, match="explicit resolution phase"),
        Session(settlement_engine) as s,
        s.begin(),
    ):
        resolution = stage_resolution(s, request, hold)
        s.execute(text("SELECT bam_finance.validate_resolution_v1(:id,NULL)"), {"id": resolution})
    with Session(settlement_engine) as s:
        assert s.scalar(select(FinancialReservation.state)) == "CLAIMED"
        assert s.scalar(select(FinancialBudget.held)) == 3


def retained_expense(
    engine: Engine, request: DispatchRequest, amount: Decimal, kind: ExpenseKind = "REPORT"
) -> RetainedEffect:
    fact = replace(
        FACT,
        attribution=request.attribution,
        key=replace(FACT.key, external_event_key=str(request.dispatch_id)),
    )
    with Session(engine) as s:
        command = replace(statement(ingest(s, fact), fact), target_amount=amount, kind=kind)
        result = submit(s, command, fact)
        s.commit()
        assert result.posting_id is not None
    with Session(engine) as s, s.begin():
        repo = FinancialExposureRepository(s, clock=now)
        repo.acquire(ACCOUNT, "USD")
        assert repo.reconcile() == 1
    return RetainedEffect(result.posting_id, command)


@pytest.mark.parametrize(
    "amount,kind",
    [(Decimal("1.5"), "REPORT"), (Decimal("-1"), "CREDIT"), (Decimal("120"), "REPORT")],
)
def test_terminal_settlement_pg06_actual_credit_and_overcap_are_not_clipped(
    settlement_engine: Engine, amount: Decimal, kind: ExpenseKind
) -> None:
    request, hold = prepare_claim(settlement_engine)
    effect = retained_expense(settlement_engine, request, amount, kind)
    with Session(settlement_engine) as s, s.begin():
        resolution = stage_resolution(s, request, hold, (effect,))
        s.execute(text("SELECT bam_finance.apply_terminal_v1(:id)"), {"id": resolution})
    with Session(settlement_engine) as s:
        assert s.execute(text("SELECT held,net_expense FROM sbam.financial_budgets")).one() == (
            0,
            amount,
        )
        assert s.scalar(select(FinancialReservation.state)) == "RESOLVED"
        assert (
            s.scalar(text("SELECT actual_total FROM sbam.financial_terminal_resolutions")) == amount
        )


def test_terminal_settlement_pg07_expired_proof_retains_claim_and_hold(
    settlement_engine: Engine,
) -> None:
    from sqlalchemy.exc import DBAPIError

    request, hold = prepare_claim(settlement_engine)
    with (
        pytest.raises(DBAPIError, match="freshness"),
        Session(settlement_engine) as s,
        s.begin(),
    ):
        resolution = stage_resolution(s, request, hold, lifetime=timedelta(seconds=1))
        s.execute(text("SELECT pg_sleep(1.05)"))
        s.execute(text("SELECT bam_finance.apply_terminal_v1(:id)"), {"id": resolution})
    with Session(settlement_engine) as s:
        assert s.scalar(select(FinancialReservation.state)) == "CLAIMED"
        assert s.scalar(select(FinancialBudget.held)) == 3
        assert s.scalar(text("SELECT count(*) FROM sbam.financial_terminal_resolutions")) == 0


def test_terminal_settlement_pg08_latest_correction_not_sum_of_targets(
    settlement_engine: Engine,
) -> None:
    engine = settlement_engine
    request, hold = prepare_claim(engine)
    original = retained_expense(engine, request, Decimal("2"))
    fact = replace(
        FACT,
        attribution=request.attribution,
        key=replace(FACT.key, external_event_key=str(request.dispatch_id)),
    )
    corrected = replace(
        original.statement,
        source_revision=1,
        expected_sequence=1,
        kind="CORRECTION",
        target_amount=Decimal("0.5"),
    )
    with Session(engine) as s:
        posted = submit(s, corrected, fact)
        s.commit()
        assert posted.posting_id is not None
    with Session(engine) as s, s.begin():
        repo = FinancialExposureRepository(s, clock=now)
        repo.acquire(ACCOUNT, "USD")
        assert repo.reconcile() == 1
    with Session(engine) as s, s.begin():
        resolution = stage_resolution(
            s, request, hold, (RetainedEffect(posted.posting_id, corrected),)
        )
        s.execute(text("SELECT bam_finance.apply_terminal_v1(:id)"), {"id": resolution})
    with Session(engine) as s:
        assert s.execute(text("SELECT held,net_expense FROM sbam.financial_budgets")).one() == (
            0,
            Decimal("0.5"),
        )
        assert s.scalar(text("SELECT count(*) FROM sbam.expense_postings")) == 2
        assert s.scalar(text("SELECT count(*) FROM sbam.financial_resolution_effects")) == 1
        assert s.scalar(
            text("SELECT actual_total FROM sbam.financial_terminal_resolutions")
        ) == Decimal("0.5")


@pytest.mark.parametrize(
    "case",
    [
        structural.test_terminal_pg01_canonical_private_upgrade_drift_empty_roundtrip,
        structural.test_terminal_pg02_busy_financial_parent_refuses_atomically,
        structural.test_terminal_pg03_namespace_collision_is_not_adopted,
        structural.test_terminal_pg04_unknown_default_acl_refuses_before_creation,
        structural.test_terminal_pg05_parent_guard_drift_is_not_overwritten,
        structural.test_terminal_pg06_restricted_actual_login_has_no_execute_or_raw_finance_dml,
        structural.test_terminal_pg07_retained_enrollment_blocks_nonempty_downgrade,
    ],
    ids=[
        "cycle-acl",
        "busy",
        "collision",
        "default-acl",
        "guard-drift",
        "restricted-login",
        "retention",
    ],
)
def test_terminal_settlement_pg09_existing_structural_cases_same_owned_fixture(
    settlement_db: str, case: Callable[[str], None]
) -> None:
    case(settlement_db)
