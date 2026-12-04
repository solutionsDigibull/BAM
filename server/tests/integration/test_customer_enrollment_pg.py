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
