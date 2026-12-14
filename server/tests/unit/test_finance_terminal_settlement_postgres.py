"""`bam_finance.settle_v1` end-to-end on real PostgreSQL (owned scratch fixture): a reservation
created and claimed through the ROUTED `reserve_v1`/`transition_v1` (not the legacy ORM path) is
settled through `settle_v1`, which must satisfy migration 0096's own already-live
`validate_resolution_v1`/`apply_terminal_v1` exactly as the legacy path's existing tests already
prove those do. Reuses `test_terminal_finance_settlement_postgres`'s admission/invocation fixture
plumbing (`settlement_engine` et al.) so the two suites exercise the identical live schema/
triggers, not two different fixtures that happen to both pass.

RED candidate (not reviewed, not installed anywhere else, zero EXECUTE grantees on `settle_v1` —
see `docs/security/finance-authority-contract.md` and the terminal-settlement entry in
`docs/security/completion-decision-register.md`). Calls `reserve_v1`/`transition_v1`/`settle_v1`
as the superuser test connection (bypasses the ACL — there are zero grantees by design).
"""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from sbam_api.financial_reservations.reserve_security_sql import OWNER, reserve_ddl
from sbam_api.financial_reservations.settle_security_sql import settle_ddl
from sbam_api.financial_reservations.terminal_admin import enroll
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from test_expense_ledger import ACCOUNT
from test_terminal_finance_settlement_postgres import event, now

pytest_plugins = ("test_terminal_finance_settlement_postgres",)

RESERVE = "SELECT * FROM bam_finance.reserve_v1(%s,%s,%s,%s,%s,%s,%s)"
TRANSITION = "SELECT * FROM bam_finance.transition_v1(%s,%s,%s,%s,%s,%s,%s,%s)"
SETTLE = "SELECT * FROM bam_finance.settle_v1(%s,%s,%s,%s,%s,%s)"
CCY = "USD"


@pytest.fixture
def engine(settlement_engine: Engine) -> Iterator[Engine]:
    """`settlement_engine` (migrated to head, `financial_accounts`/`financial_budgets` seeded for
    `ACCOUNT`) plus `reserve_v1`/`transition_v1`/`settle_v1` installed on top. `bam_finance_owner`
    is a cluster-wide role name, not per-database, so it must be dropped after every test even
    though `settlement_db` itself is a fresh throwaway database each time."""
    eng = settlement_engine
    with eng.begin() as conn:
        conn.exec_driver_sql(
            f"CREATE ROLE {OWNER} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"
        )
        for statement_ in reserve_ddl():
            conn.exec_driver_sql(statement_, execution_options={"no_parameters": True})
        for statement_ in settle_ddl():
            conn.exec_driver_sql(statement_, execution_options={"no_parameters": True})
    try:
        yield eng
    finally:
        with eng.begin() as conn:
            conn.exec_driver_sql(f'DROP OWNED BY "{OWNER}" CASCADE')
            conn.exec_driver_sql(f'DROP ROLE IF EXISTS "{OWNER}"')


def admit_and_claim(engine: Engine) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """Build one FINANCIAL-backend invocation/attempt (same shape `prepare_claim` builds for the
    legacy-path suite), then admit and claim its dispatch through `reserve_v1`/`transition_v1`
    instead of `FinancialExposureRepository`. Returns (dispatch_id, reservation_id, claim_id,
    invocation_id)."""
    from sbam_api.accounting.repository import DispatchAuthorization, PriceCatalog
    from sbam_api.audit.models import AuditLog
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
    from test_metering_ingestion import A
    from test_metering_pricing import PRICE, WHEN

    project, invocation, attempt_id, policy = (uuid.uuid4() for _ in range(4))
    hash_ = "sha256:" + "d" * 64
    binding = DispatchPriceBinding(PRICE.id, PRICE.fingerprint(), ACCOUNT, PRICE.model, WHEN)
    # `A` already has a `tenants` row: `seed_budget` (called by `settlement_engine`) runs
    # `prepare()`, which seeds Tenant(A)/Tenant(B) — reuse it rather than invent an orphan tenant.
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
            A,
            project,
            None,
            0,
            BudgetCaps(),
            MonetaryProfile("fixture/v1", None, None, None),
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
    reservation_id, claim_id = uuid.uuid4(), uuid.uuid4()

    dsn = str(engine.url).replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn, autocommit=True) as c:
        row = c.execute(
            RESERVE, (ACCOUNT, CCY, reservation_id, attempt_id, "3.00", uuid.uuid4(), 1)
        ).fetchone()
        assert row is not None and row[0] == "applied"
    with Session(engine) as s, s.begin():
        loaded = s.get(AdmissionAttempt, attempt_id)
        assert loaded is not None
        loaded.state = "ADMITTED"
        loaded.transition_version = 2
        loaded.financial_reservation_id = reservation_id
        loaded.admitted_at = now()
        loaded.changed_at = loaded.admitted_at
        s.flush()
        event(s, loaded, "PREPARED")
    with psycopg.connect(dsn, autocommit=True) as c:
        row = c.execute(
            TRANSITION,
            (ACCOUNT, CCY, reservation_id, uuid.uuid4(), 1, 2, "CLAIM", claim_id),
        ).fetchone()
        assert row is not None and row[0] == "applied"
    with Session(engine) as s, s.begin():
        loaded = s.get(AdmissionAttempt, attempt_id)
        assert loaded is not None
        loaded.state = "CLAIMED"
        loaded.transition_version = 3
        loaded.claim_id = claim_id
        loaded.claimed_at = now()
        loaded.changed_at = loaded.claimed_at
        s.flush()
        event(s, loaded, "ADMITTED")
    return attempt_id, reservation_id, claim_id, invocation


def test_terminal_settle_pg01_routed_reservation_settles_verified_zero(engine: Engine) -> None:
    _dispatch_id, reservation_id, claim_id, _invocation = admit_and_claim(engine)
    authority = uuid.uuid4()
    with Session(engine) as s, s.begin():
        gen = enroll(
            s,
            ACCOUNT,
            authority,
            key_version="fixture v1",
            by="test-operator",
            evidence_sha256="sha256:" + "e" * 64,
        )
        assert gen == 1

    dsn = str(engine.url).replace("postgresql+psycopg://", "postgresql://", 1)
    operation_id = uuid.uuid4()
    result_sha256 = "sha256:" + "f" * 64
    with psycopg.connect(dsn, autocommit=True) as c:
        row = c.execute(
            SETTLE, (ACCOUNT, CCY, reservation_id, operation_id, claim_id, result_sha256)
        ).fetchone()
        assert row is not None
        outcome, rid, rrev, brev = row
        assert (outcome, rid, rrev, brev) == ("applied", reservation_id, 3, 4)
        # Replay: same args, same outcome, no second RESOLVE event.
        row2 = c.execute(
            SETTLE, (ACCOUNT, CCY, reservation_id, operation_id, claim_id, result_sha256)
        ).fetchone()
        assert row2 is not None and tuple(row2) == ("replay", reservation_id, 3, 4)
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
        assert (
            s.scalar(
                text(
                    "SELECT status FROM sbam.financial_terminal_resolutions WHERE reservation_id=:r"
                ),
                {"r": reservation_id},
            )
            == "VERIFIED_ZERO"
        )


def test_terminal_settle_pg02_no_enrollment_refused(engine: Engine) -> None:
    _dispatch_id, reservation_id, claim_id, _invocation = admit_and_claim(engine)
    dsn = str(engine.url).replace("postgresql+psycopg://", "postgresql://", 1)
    with (
        psycopg.connect(dsn, autocommit=True) as c,
        pytest.raises(psycopg.errors.Error, match="finance authority unavailable"),
    ):
        c.execute(
            SETTLE,
            (ACCOUNT, CCY, reservation_id, uuid.uuid4(), claim_id, "sha256:" + "f" * 64),
        )


def test_terminal_settle_pg03_wrong_claim_refused(engine: Engine) -> None:
    _dispatch_id, reservation_id, _claim_id, _invocation = admit_and_claim(engine)
    with Session(engine) as s, s.begin():
        enroll(
            s,
            ACCOUNT,
            uuid.uuid4(),
            key_version="fixture v1",
            by="test-operator",
            evidence_sha256="sha256:" + "e" * 64,
        )
    dsn = str(engine.url).replace("postgresql+psycopg://", "postgresql://", 1)
    with (
        psycopg.connect(dsn, autocommit=True) as c,
        pytest.raises(psycopg.errors.Error, match="finance authority unavailable"),
    ):
        c.execute(
            SETTLE,
            (ACCOUNT, CCY, reservation_id, uuid.uuid4(), uuid.uuid4(), "sha256:" + "f" * 64),
        )
