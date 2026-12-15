"""Owned PG first-enrollment mutation proof with synthetic verified proof/authority.

Not real IdP, canonical migration, production purpose privilege or caller activation proof.
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sbam_api.core.auth import CurrentUser
from sbam_api.identity.enrollment import EnrollmentStage, FullAuthenticationProof
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard
from sbam_api.identity.repositories.enrollment import GuardedFirstEnrollment
from sbam_api.identity.session_models import CustomerSessionChallenge
from sbam_api.identity.session_policy import Binding, SessionRole, defaults
from sbam_api.identity.session_transactions import CurrentAuthority, CustomerContext, RecoveryPermit
from sqlalchemy import Engine, Table, column, func, insert, select, table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import test_central_identity_security_pg as central_fixture
from . import test_guarded_session_mutations_pg as mutation_fixture

_base_database = central_fixture.database
_mutation_database = mutation_fixture.database
_stack_up = central_fixture._stack_up
records = central_fixture.records
NOW = central_fixture.NOW
pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database(
    _mutation_database: tuple[Engine, Engine, dict[str, Table]],
) -> tuple[Engine, Engine, dict[str, Table]]:
    owner, probe, tables = _mutation_database
    challenge = cast(Table, CustomerSessionChallenge.__table__).to_metadata(
        tables["users"].metadata
    )
    challenge.create(owner)
    tables[challenge.name] = challenge
    with probe.connect() as connection:
        role = connection.scalar(text("SELECT session_user"))
    assert isinstance(role, str) and role.startswith("central_probe_")
    with owner.begin() as connection:
        # Expand the shared fixture's minimal audit parent for the REAL audit writer;
        # this is still a fixture schema, not canonical migration/privilege acceptance.
        connection.execute(
            text(
                "ALTER TABLE sbam.audit_log "
                "ADD COLUMN tenant_id uuid, "
                "ADD COLUMN actor_id varchar(255) DEFAULT 'SYSTEM' NOT NULL,"
                "ADD COLUMN action varchar(100) DEFAULT 'fixture-parent' NOT NULL,"
                "ADD COLUMN entity_type varchar(64) DEFAULT 'fixture' NOT NULL,"
                "ADD COLUMN entity_id varchar(255), "
                "ADD COLUMN before jsonb, ADD COLUMN after jsonb,"
                "ADD COLUMN correlation_id varchar(64) DEFAULT 'fixture' NOT NULL,"
                "ADD COLUMN idempotency_key varchar(200), "
                "ADD COLUMN at timestamptz DEFAULT now() NOT NULL"
            )
        )
        connection.execute(text(f'GRANT SELECT,INSERT ON sbam.audit_log TO "{role}"'))
        connection.execute(
            text(f'GRANT SELECT,INSERT ON sbam.customer_session_challenges TO "{role}"')
        )
        connection.execute(text(f'GRANT INSERT ON sbam.customer_session_leases TO "{role}"'))
        # The enrollment/reauthentication/step-up writers still do DIRECT ORM DML on
        # the journal and lease. They have no production route yet; each needs its
        # own reviewed routine (like `apply_lease_mutation_v1`) BEFORE it is wired,
        # and this synthetic grant must then go away.
        connection.execute(text(f'GRANT INSERT ON sbam.customer_session_operations TO "{role}"'))
        connection.execute(text(f'GRANT UPDATE ON sbam.customer_session_leases TO "{role}"'))
    return owner, probe, tables


class FixtureAuthority:
    """Explicit fake current authority; actual subject/role validation is separate."""

    def __init__(
        self,
        session: Session,
        proof: FullAuthenticationProof,
        capture: CentralCapture,
        permit: RecoveryPermit,
    ) -> None:
        self.session, self.proof, self.capture, self.permit = session, proof, capture, permit
        self.root = session.get_transaction()

    def assert_recovery(
        self, session: Session, context: CustomerContext, permit: RecoveryPermit
    ) -> None:
        assert session is self.session and context == self.proof.context and permit == self.permit
        assert session.get_transaction() is self.root

    def assert_admission(self, session: Session, context: CustomerContext, admission: Any) -> None:
        self.assert_recovery(session, context, self.permit)
        assert admission.tenant_id == UUID(context.tenant_id) and admission.actor_id == UUID(
            context.actor_id
        )
        assert (admission.principal_id, admission.issuer_id, admission.family_id) == (
            self.capture.principal_id,
            self.capture.issuer_id,
            self.capture.family_id,
        )

    def assert_login_user(
        self, session: Session, context: CustomerContext, user: CurrentUser
    ) -> SessionRole:
        self.assert_recovery(session, context, self.permit)
        assert user == self.proof.user
        return SessionRole.FDE

    def current(self) -> CurrentAuthority:
        return CurrentAuthority(
            self.proof.context, self.proof.binding, (defaults(SessionRole.FDE),)
        )


@pytest.fixture
def evidence(
    records: dict[str, Any],
) -> tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit]:
    context = CustomerContext(str(records["user"]), str(records["tenant"]))
    proof = FullAuthenticationProof(
        context,
        Binding(
            "https://idp.example/" + str(records["issuer"]),
            "subject",
            "sid",
            str(uuid4()),
            "web",
            context.tenant_id,
            1,
        ),
        uuid4(),
        "a" * 64,
        NOW,
        NOW + timedelta(microseconds=100),
        NOW + timedelta(seconds=1),
        NOW + timedelta(seconds=31),
        NOW + timedelta(minutes=5),
        CurrentUser(
            UUID(context.actor_id),
            "subject",
            UUID(context.tenant_id),
            frozenset({"sbam-fde"}),
            session_id="sid",
            client_id="web",
            auth_time=int(NOW.timestamp()),
            acr="1",
            email="synthetic@example.test",
            email_verified=True,
        ),
    )
    return (
        proof,
        CentralCapture(records["issuer"], records["principal"], records["family"], 1, 1),
        RecoveryPermit(context, "deployment", 1, NOW + timedelta(seconds=40)),
    )


@pytest.fixture
def session(
    database: tuple[Engine, Engine, dict[str, Table]],
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> Iterator[Session]:
    current = Session(database[1], expire_on_commit=False)
    current.info["tenant_id"] = UUID(evidence[0].context.tenant_id)
    current.connection()
    try:
        yield current
    finally:
        current.rollback()
        current.close()


def _stage(
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    *,
    now: list[Any] | None = None,
) -> Any:
    proof, capture, permit = evidence
    guard = FixtureAuthority(session, proof, capture, permit)
    return GuardedFirstEnrollment(
        session,
        proof,
        cast(CustomerAuthorityGuard, guard),
        permit,
        clock=lambda: now[0] if now is not None else NOW + timedelta(seconds=2),
    ).stage(capture, tenant_binding_revision=1, retain_until=NOW + timedelta(days=1))


def _counts(owner: Engine, proof: FullAuthenticationProof) -> list[int]:
    names = (
        "customer_session_admissions",
        "customer_session_leases",
        "customer_session_challenges",
        "customer_session_operations",
    )
    with owner.connect() as connection:
        return [
            connection.execute(
                select(func.count())
                .select_from(table(name, schema="sbam"))
                .where(column("tenant_id") == UUID(proof.context.tenant_id)),
            ).scalar_one()
            for name in names
        ]


def test_enrollment_pg_first_commit_records_single_exact_lineage(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> None:
    receipt = _stage(session, evidence)
    assert receipt.stage == EnrollmentStage.STAGED
    session.commit()
    assert _counts(database[0], evidence[0]) == [1, 1, 1, 1]
    with database[0].connect() as connection:
        row = connection.execute(
            text(
                "SELECT initial_auth_at,last_interactive_at,auth_generation "
                "FROM sbam.customer_session_leases WHERE id=:id"
            ),
            {"id": receipt.lease_id},
        ).one()
        assert tuple(row) == (NOW, NOW + timedelta(seconds=2), 1)
        audit = connection.execute(
            text(
                "SELECT actor_id,action,entity_id FROM sbam.audit_log "
                "WHERE tenant_id=:tenant AND idempotency_key=:key"
            ),
            {"tenant": UUID(evidence[0].context.tenant_id), "key": evidence[0].operation_id},
        ).one()
        assert tuple(audit) == (
            evidence[0].context.actor_id,
            "customer_session.enrolled",
            str(receipt.lease_id),
        )


def test_enrollment_pg_exact_retry_is_replay_without_activity_touch(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> None:
    first = _stage(session, evidence)
    session.commit()
    session.connection()
    retry = _stage(session, evidence, now=[NOW + timedelta(seconds=5)])
    assert retry.stage == EnrollmentStage.REPLAY and retry.lease_id == first.lease_id
    session.commit()
    assert _counts(database[0], evidence[0]) == [1, 1, 1, 1]
    with database[0].connect() as connection:
        assert connection.scalar(
            text("SELECT last_interactive_at FROM sbam.customer_session_leases WHERE id=:id"),
            {"id": first.lease_id},
        ) == NOW + timedelta(seconds=2)


@pytest.mark.parametrize("fault", ["admission-revoked", "new-lease", "new-proof"])
def test_enrollment_pg_retained_lineage_cannot_be_reset(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    fault: str,
) -> None:
    first = _stage(session, evidence)
    session.commit()
    proof, capture, permit = evidence
    if fault == "admission-revoked":
        with database[0].begin() as connection:
            connection.execute(
                text(
                    "UPDATE sbam.customer_session_admissions SET revoked=true,"
                    "terminal_reason='revoked' WHERE id=:id"
                ),
                {"id": first.admission_id},
            )
    elif fault == "new-lease":
        proof = replace(proof, binding=replace(proof.binding, lease_id=str(uuid4())))
    else:
        proof = replace(proof, proof_id=uuid4())
    session.connection()
    with pytest.raises((ValueError, RuntimeError)):
        _stage(session, (proof, capture, permit))
    session.rollback()
    assert _counts(database[0], proof) == [1, 1, 1, 1]


def test_enrollment_pg_expired_proof_after_insert_requires_atomic_owner_rollback(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [NOW + timedelta(seconds=2)]
    execute = session.execute

    def delayed(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = execute(statement, *args, **kwargs)
        if statement.is_insert:
            clock[0] = evidence[0].valid_until
        return result

    monkeypatch.setattr(session, "execute", delayed)
    with pytest.raises(ValueError, match="expired"):
        _stage(session, evidence, now=clock)
    session.rollback()
    assert _counts(database[0], evidence[0]) == [0, 0, 0, 0]


def test_enrollment_pg_consumed_nonce_cannot_publish_another_sid(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    records: dict[str, Any],
) -> None:
    _stage(session, evidence)
    session.commit()
    family = uuid4()
    with database[0].begin() as connection:
        connection.execute(
            insert(database[2]["global_session_families"]),
            {
                "family_id": family,
                "issuer_id": records["issuer"],
                "principal_id": records["principal"],
                "subject": "subject",
                "keycloak_sid": "sid-2",
                "family_generation": 1,
                "state": "ACTIVE",
                "first_observed_at": NOW,
                "retain_until": NOW + timedelta(days=1),
                "audit_id": records["audit"],
                "created_at": NOW,
                "updated_at": NOW,
                "row_version": 1,
            },
        )
    proof = replace(
        evidence[0],
        proof_id=uuid4(),
        user=replace(evidence[0].user, session_id="sid-2"),
        binding=replace(evidence[0].binding, keycloak_sid="sid-2", lease_id=str(uuid4())),
    )
    capture = replace(evidence[1], family_id=family)
    session.connection()
    with pytest.raises(IntegrityError):
        _stage(session, (proof, capture, evidence[2]))
    session.rollback()
    assert _counts(database[0], proof) == [1, 1, 1, 1]


def _reauth_evidence(
    original: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit]:
    proof, capture, permit = original
    return (
        replace(
            proof,
            binding=replace(proof.binding, lease_id=str(uuid4())),
            proof_id=uuid4(),
            nonce_digest="b" * 64,
            authenticated_at=NOW + timedelta(seconds=10),
            challenge_started_at=NOW + timedelta(seconds=9),
            verified_at=NOW + timedelta(seconds=11),
            valid_until=NOW + timedelta(seconds=39),
            user=replace(proof.user, auth_time=int((NOW + timedelta(seconds=10)).timestamp())),
        ),
        capture,
        permit,
    )


def _replace_stage(
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    admission_id: UUID,
    previous_lease_id: UUID,
    *,
    revision: int = 1,
    clock: list[Any] | None = None,
) -> Any:
    from sbam_api.identity.repositories.reauthentication import (
        GuardedReauthentication,
        ReplacementTarget,
    )

    proof, capture, permit = evidence
    return GuardedReauthentication(
        session,
        proof,
        cast(CustomerAuthorityGuard, FixtureAuthority(session, proof, capture, permit)),
        permit,
        clock=lambda: clock[0] if clock else NOW + timedelta(seconds=12),
    ).stage(
        ReplacementTarget(admission_id, previous_lease_id, 1, revision),
        capture,
        tenant_binding_revision=1,
        retain_until=NOW + timedelta(days=1),
    )


def test_reauthentication_pg_retains_siblings_advances_once_and_replays(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> None:
    first = _stage(session, evidence)
    session.commit()
    sibling = uuid4()
    with database[0].begin() as connection:
        lease_table = database[2]["customer_session_leases"]
        old = dict(
            connection.execute(select(lease_table).where(lease_table.c.id == first.lease_id))
            .mappings()
            .one()
        )
        connection.execute(insert(lease_table), {**old, "id": sibling, "client_id": "other-web"})
    fresh = _reauth_evidence(evidence)
    session.connection()
    replacement = _replace_stage(session, fresh, first.admission_id, first.lease_id)
    assert replacement.stage == EnrollmentStage.STAGED
    session.commit()
    with database[0].connect() as connection:
        generations = {
            row[0]: row[1]
            for row in connection.execute(
                text(
                    "SELECT id,auth_generation FROM sbam.customer_session_leases "
                    "WHERE admission_id=:id"
                ),
                {"id": first.admission_id},
            ).all()
        }
        assert generations == {first.lease_id: 1, sibling: 1, replacement.lease_id: 2}
        admission = connection.execute(
            text(
                "SELECT auth_generation,row_version,latest_full_auth_at "
                "FROM sbam.customer_session_admissions WHERE id=:id"
            ),
            {"id": first.admission_id},
        ).one()
        assert tuple(admission) == (2, 2, fresh[0].authenticated_at)
    session.connection()
    assert (
        _replace_stage(session, fresh, first.admission_id, first.lease_id).stage
        == EnrollmentStage.REPLAY
    )
    session.commit()
    assert _counts(database[0], evidence[0]) == [1, 3, 2, 2]


@pytest.mark.parametrize("fault", ["revision", "stepup", "clock", "nonce", "new-proof"])
def test_reauthentication_pg_bad_target_or_reused_proof_never_advances(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    fault: str,
) -> None:
    first = _stage(session, evidence)
    session.commit()
    fresh = _reauth_evidence(evidence)
    if fault == "clock":
        with database[0].begin() as connection:
            connection.execute(
                text("UPDATE sbam.customer_session_leases SET observed_at=:at WHERE id=:id"),
                {"id": first.lease_id, "at": NOW + timedelta(seconds=13)},
            )
    elif fault == "stepup":
        with database[0].begin() as connection:
            connection.execute(
                text(
                    "UPDATE sbam.customer_session_leases SET step_up_at=:at,observed_at=:at "
                    "WHERE id=:id"
                ),
                {"id": first.lease_id, "at": fresh[0].authenticated_at},
            )
    elif fault == "nonce":
        fresh = (replace(fresh[0], nonce_digest=evidence[0].nonce_digest), fresh[1], fresh[2])
    elif fault == "new-proof":
        session.connection()
        _replace_stage(session, fresh, first.admission_id, first.lease_id)
        session.commit()
        fresh = (replace(fresh[0], proof_id=uuid4()), fresh[1], fresh[2])
    session.connection()
    with pytest.raises((ValueError, RuntimeError, IntegrityError)):
        _replace_stage(
            session,
            fresh,
            first.admission_id,
            first.lease_id,
            revision=9 if fault == "revision" else 1,
        )
    session.rollback()
    with database[0].connect() as connection:
        assert connection.scalar(
            text("SELECT auth_generation FROM sbam.customer_session_admissions WHERE id=:id"),
            {"id": first.admission_id},
        ) == (2 if fault == "new-proof" else 1)


def test_reauthentication_pg_expiry_after_generation_update_requires_whole_rollback(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _stage(session, evidence)
    session.commit()
    fresh = _reauth_evidence(evidence)
    session.connection()
    clock = [NOW + timedelta(seconds=12)]
    original = session.execute

    def delayed(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = original(statement, *args, **kwargs)
        if statement.is_update:
            clock[0] = fresh[0].valid_until
        return result

    monkeypatch.setattr(session, "execute", delayed)
    with pytest.raises(ValueError, match="expired"):
        _replace_stage(session, fresh, first.admission_id, first.lease_id, clock=clock)
    session.rollback()
    assert _counts(database[0], evidence[0]) == [1, 1, 1, 1]
    with database[0].connect() as connection:
        assert (
            connection.scalar(
                text("SELECT auth_generation FROM sbam.customer_session_admissions WHERE id=:id"),
                {"id": first.admission_id},
            )
            == 1
        )


def _step_up_stage(
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    first: Any,
    *,
    clock: list[Any] | None = None,
) -> Any:
    from sbam_api.identity.repositories.reauthentication import ReplacementTarget
    from sbam_api.identity.repositories.step_up import GuardedStepUp, StepUpTarget

    proof, capture, permit = evidence
    return GuardedStepUp(
        session,
        proof,
        cast(CustomerAuthorityGuard, FixtureAuthority(session, proof, capture, permit)),
        permit,
        clock=lambda: clock[0] if clock else NOW + timedelta(seconds=12),
    ).stage(
        StepUpTarget(ReplacementTarget(first.admission_id, first.lease_id, 1, 1), 1),
        retain_until=NOW + timedelta(days=1),
    )


def _step_up_evidence(
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    first: Any,
) -> tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit]:
    proof, capture, permit = _reauth_evidence(evidence)
    return (
        replace(
            proof,
            binding=replace(proof.binding, lease_id=str(first.lease_id)),
            user=replace(proof.user, acr="2"),
        ),
        capture,
        permit,
    )


def test_step_up_pg_mfa_consumed_once_preserves_auth_activity_and_generation(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> None:
    first = _stage(session, evidence)
    session.commit()
    fresh = _step_up_evidence(evidence, first)
    session.connection()
    receipt = _step_up_stage(session, fresh, first)
    assert receipt.stage == EnrollmentStage.STAGED and receipt.lease_id == first.lease_id
    session.commit()
    with database[0].connect() as connection:
        row = connection.execute(
            text(
                "SELECT initial_auth_at,last_interactive_at,auth_generation,step_up_at,row_version "
                "FROM sbam.customer_session_leases WHERE id=:id"
            ),
            {"id": first.lease_id},
        ).one()
        assert tuple(row) == (NOW, NOW + timedelta(seconds=2), 1, fresh[0].authenticated_at, 2)
    session.connection()
    assert _step_up_stage(session, fresh, first).stage == EnrollmentStage.REPLAY
    session.commit()
    assert _counts(database[0], fresh[0]) == [1, 1, 2, 2]


@pytest.mark.parametrize("fault", ["acr", "nonce", "expired-idle", "generation"])
def test_step_up_pg_invalid_or_terminal_state_never_renews_session(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    fault: str,
) -> None:
    from sbam_api.core.conventions import ApiError

    first = _stage(session, evidence)
    session.commit()
    fresh = _step_up_evidence(evidence, first)
    if fault == "acr":
        fresh = (replace(fresh[0], user=replace(fresh[0].user, acr="1")), fresh[1], fresh[2])
    elif fault == "nonce":
        fresh = (replace(fresh[0], nonce_digest=evidence[0].nonce_digest), fresh[1], fresh[2])
    elif fault == "expired-idle":
        with database[0].begin() as connection:
            connection.execute(
                text("UPDATE sbam.customer_session_leases SET idle_seconds=5 WHERE id=:id"),
                {"id": first.lease_id},
            )
    else:
        with database[0].begin() as connection:
            connection.execute(
                text("UPDATE sbam.customer_session_admissions SET auth_generation=2 WHERE id=:id"),
                {"id": first.admission_id},
            )
    session.connection()
    with pytest.raises((ValueError, RuntimeError, IntegrityError, ApiError)):
        _step_up_stage(session, fresh, first)
    session.rollback()
    assert _counts(database[0], fresh[0]) == [1, 1, 1, 1]
    with database[0].connect() as connection:
        row = connection.execute(
            text(
                "SELECT row_version,step_up_at,last_interactive_at "
                "FROM sbam.customer_session_leases WHERE id=:id"
            ),
            {"id": first.lease_id},
        ).one()
        assert tuple(row) == (1, None, NOW + timedelta(seconds=2))


def test_step_up_pg_expiry_after_update_requires_security_evidence_rollback(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _stage(session, evidence)
    session.commit()
    fresh = _step_up_evidence(evidence, first)
    session.connection()
    clock = [NOW + timedelta(seconds=12)]
    original = session.execute

    def delayed(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = original(statement, *args, **kwargs)
        if statement.is_update:
            clock[0] = fresh[0].valid_until
        return result

    monkeypatch.setattr(session, "execute", delayed)
    with pytest.raises(ValueError, match="expired"):
        _step_up_stage(session, fresh, first, clock=clock)
    session.rollback()
    assert _counts(database[0], fresh[0]) == [1, 1, 1, 1]
    with database[0].connect() as connection:
        assert (
            connection.scalar(
                text("SELECT step_up_at FROM sbam.customer_session_leases WHERE id=:id"),
                {"id": first.lease_id},
            )
            is None
        )


class _ElevatedAuthority(FixtureAuthority):
    """Same fixture authority, but `current()` reports an ADMIN-level live policy (8h absolute) —
    the grant a privileged step-up ceremony checks against, independent of what the lease was
    first issued under (FDE, 12h absolute)."""

    def current(self) -> CurrentAuthority:
        return CurrentAuthority(
            self.proof.context, self.proof.binding, (defaults(SessionRole.ADMIN),)
        )


def test_step_up_pg_at_7h59m_never_extends_the_original_8h_absolute_deadline(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> None:
    """session-persistence-contract.md:86 - "In-session step-up cannot extend initial absolute
    lifetime. Admin step-up at 7h59m must not allow an original 8h absolute lease past its
    deadline." The lease is first issued under FDE limits (12h absolute) at NOW; ordinary activity
    keeps it alive for hours (simulated here by advancing last_interactive_at/observed_at, exactly
    as the real `admit_session_v1` SQL path does on every ordinary request - only the ABSOLUTE
    anchor is under test here); an admin-level step-up ceremony at T+7h59m tightens the cap to
    ADMIN's 8h (`strictest`, ever-tightening) but must anchor it on the ORIGINAL `initial_auth_at`,
    not the step-up's own later authentication instant."""
    from sbam_api.identity.repositories.enrollment import EnrollmentUnavailableError
    from sbam_api.identity.repositories.reauthentication import ReplacementTarget
    from sbam_api.identity.repositories.step_up import GuardedStepUp, StepUpTarget

    first = _stage(session, evidence)  # FDE first login at NOW: initial_auth_at=NOW, absolute=12h
    session.commit()

    near_deadline = NOW + timedelta(hours=7, minutes=59)
    original_deadline = NOW + timedelta(hours=8)

    with database[0].begin() as connection:
        connection.execute(
            text(
                "UPDATE sbam.customer_session_leases SET last_interactive_at=:at,observed_at=:at "
                "WHERE id=:id"
            ),
            {"id": first.lease_id, "at": near_deadline},
        )

    step_up_proof = replace(
        evidence[0],
        proof_id=uuid4(),
        binding=replace(evidence[0].binding, lease_id=str(first.lease_id)),
        nonce_digest="b" * 64,
        authenticated_at=near_deadline,
        challenge_started_at=near_deadline - timedelta(seconds=1),
        verified_at=near_deadline + timedelta(seconds=1),
        valid_until=near_deadline + timedelta(seconds=31),
        source_expires_at=near_deadline + timedelta(minutes=5),
        user=replace(evidence[0].user, acr="2", auth_time=int(near_deadline.timestamp())),
    )
    session.connection()
    receipt = GuardedStepUp(
        session,
        step_up_proof,
        cast(
            CustomerAuthorityGuard,
            _ElevatedAuthority(session, step_up_proof, evidence[1], evidence[2]),
        ),
        evidence[2],
        clock=lambda: near_deadline + timedelta(seconds=2),
    ).stage(
        StepUpTarget(ReplacementTarget(first.admission_id, first.lease_id, 1, 1), 1),
        retain_until=NOW + timedelta(days=1),
    )
    assert receipt.stage == EnrollmentStage.STAGED
    # The step-up happened at T+7h59m but the session still expires at the ORIGINAL T+8h, not
    # T+7h59m+8h: the absolute deadline never moved.
    assert receipt.expires_at == original_deadline
    session.commit()
    with database[0].connect() as connection:
        row = connection.execute(
            text(
                "SELECT initial_auth_at,absolute_seconds,step_up_at,row_version "
                "FROM sbam.customer_session_leases WHERE id=:id"
            ),
            {"id": first.lease_id},
        ).one()
        assert tuple(row) == (NOW, 28800, near_deadline, 2)

    # Real enforcement, not just an untouched column: a second privileged ceremony attempted just
    # AFTER the original 8h deadline is refused as expired, even though the lease was legitimately
    # stepped-up and active only one second (of real time) earlier.
    past_deadline = original_deadline + timedelta(seconds=1)
    later_proof = replace(
        step_up_proof,
        proof_id=uuid4(),
        nonce_digest="c" * 64,
        authenticated_at=past_deadline,
        challenge_started_at=past_deadline - timedelta(seconds=1),
        verified_at=past_deadline + timedelta(seconds=1),
        valid_until=past_deadline + timedelta(seconds=31),
        source_expires_at=past_deadline + timedelta(minutes=5),
        user=replace(step_up_proof.user, auth_time=int(past_deadline.timestamp())),
    )
    session.connection()
    with pytest.raises(EnrollmentUnavailableError, match="step-up active session unavailable"):
        GuardedStepUp(
            session,
            later_proof,
            cast(
                CustomerAuthorityGuard,
                _ElevatedAuthority(session, later_proof, evidence[1], evidence[2]),
            ),
            evidence[2],
            clock=lambda: past_deadline + timedelta(seconds=2),
        ).stage(
            StepUpTarget(ReplacementTarget(first.admission_id, first.lease_id, 1, 1), 2),
            retain_until=NOW + timedelta(days=1),
        )
    session.rollback()
    with database[0].connect() as connection:
        row = connection.execute(
            text(
                "SELECT absolute_seconds,row_version FROM sbam.customer_session_leases "
                "WHERE id=:id"
            ),
            {"id": first.lease_id},
        ).one()
        assert tuple(row) == (28800, 2)  # the refused ceremony changed nothing


def _publication_owner(
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    clock: list[Any],
) -> Any:
    from sbam_api.identity.authentication_commit import AuthenticationCommitOwner

    proof, capture, permit = evidence
    return AuthenticationCommitOwner(
        session,
        proof,
        cast(CustomerAuthorityGuard, FixtureAuthority(session, proof, capture, permit)),
        permit,
        clock=lambda: clock[0],
    )


def test_authentication_commit_pg_acknowledges_exact_first_enrollment_root(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> None:
    clock = [NOW + timedelta(seconds=2)]
    result = _publication_owner(session, evidence, clock).execute(
        lambda current: _stage(current, evidence, now=clock)
    )
    assert result.published and result.cleanup_complete
    assert _counts(database[0], evidence[0]) == [1, 1, 1, 1]


def test_authentication_commit_pg_callback_commit_is_refused_before_publication(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
) -> None:
    from sbam_api.identity.session_transactions import Commit

    clock = [NOW + timedelta(seconds=2)]

    def premature(current: Session) -> Any:
        staged = _stage(current, evidence, now=clock)
        current.commit()
        return staged

    result = _publication_owner(session, evidence, clock).execute(premature)
    assert result.committed == Commit.NO and not result.published
    assert _counts(database[0], evidence[0]) == [0, 0, 0, 0]


def test_authentication_commit_pg_lost_ack_is_unknown_not_automatic_retry(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_api.identity.session_transactions import Commit

    clock = [NOW + timedelta(seconds=2)]
    commit = session.commit

    def lost_ack() -> None:
        commit()
        raise OSError("synthetic acknowledgement lost")

    monkeypatch.setattr(session, "commit", lost_ack)
    owner = _publication_owner(session, evidence, clock)
    result = owner.execute(lambda current: _stage(current, evidence, now=clock))
    assert result.committed == Commit.UNKNOWN and not result.published
    assert _counts(database[0], evidence[0]) == [1, 1, 1, 1]
    assert owner.execute(lambda _: pytest.fail("must reconcile, not retry")).committed == Commit.NO


def test_authentication_commit_pg_final_flush_expiry_rolls_back_all_staged_evidence(
    database: tuple[Engine, Engine, dict[str, Table]],
    session: Session,
    evidence: tuple[FullAuthenticationProof, CentralCapture, RecoveryPermit],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_api.identity.session_transactions import Commit

    clock = [NOW + timedelta(seconds=2)]
    owner = _publication_owner(session, evidence, clock)
    flush = session.flush

    def stage(current: Session) -> Any:
        receipt = _stage(current, evidence, now=clock)

        def delayed_flush(*args: Any, **kwargs: Any) -> None:
            flush(*args, **kwargs)
            clock[0] = evidence[0].valid_until

        monkeypatch.setattr(current, "flush", delayed_flush)
        return receipt

    result = owner.execute(stage)
    assert result.committed == Commit.NO and not result.published
    assert _counts(database[0], evidence[0]) == [0, 0, 0, 0]
