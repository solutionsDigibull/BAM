"""First-enrollment contracts and mocked SQL; not JWT or actual PG acceptance."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.identity.enrollment import EnrollmentStage, FullAuthenticationProof
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard
from sbam_api.identity.repositories.enrollment import GuardedFirstEnrollment
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSessionChallenge,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sbam_api.identity.session_policy import Binding, SessionRole, defaults
from sbam_api.identity.session_transactions import CurrentAuthority, CustomerContext, RecoveryPermit
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def proof() -> FullAuthenticationProof:
    context = CustomerContext(str(uuid4()), str(uuid4()))
    return FullAuthenticationProof(
        context,
        Binding("https://idp.example", "subject", "sid", str(uuid4()), "web", context.tenant_id, 1),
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


class World:
    def __init__(self) -> None:
        self.proof = proof()
        self.now = NOW + timedelta(seconds=2)
        self.capture = CentralCapture(uuid4(), uuid4(), uuid4(), 1, 1)
        self.permit = RecoveryPermit(
            self.proof.context, "deployment", 1, NOW + timedelta(seconds=40)
        )
        self.mock = Mock(spec=Session)
        self.mock.get_transaction.return_value = object()
        self.mock.in_transaction.return_value = True
        self.mock.in_nested_transaction.return_value = False
        self.mock.is_active = True
        self.mock.info = {"tenant_id": UUID(self.proof.context.tenant_id)}
        self.mock.get_bind.return_value = SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql")
        )
        self.mock.new, self.mock.dirty, self.mock.deleted = (), (), ()
        self.mock.no_autoflush = nullcontext()
        self.authority = Mock(spec=CustomerAuthorityGuard)
        self.authority.assert_login_user.return_value = SessionRole.FDE
        self.authority.current.return_value = CurrentAuthority(
            self.proof.context, self.proof.binding, (defaults(SessionRole.FDE),)
        )
        self.rows: dict[str, Any] = {}
        self.writes: list[Any] = []
        self.reads: list[Any] = []
        models = {
            m.__tablename__: m
            for m in (
                CustomerAdmission,
                CustomerSessionLease,
                CustomerSessionChallenge,
                CustomerSessionOperation,
            )
        }

        def execute(statement: Any) -> Any:
            self.writes.append(statement)
            values = statement.compile().params
            values["id"] = values.get("id") or uuid4()
            self.rows[statement.table.name] = models[statement.table.name](**values)
            result = Mock()
            result.scalar_one_or_none.return_value = values["id"]
            return result

        def scalar(statement: Any) -> Any:
            self.reads.append(statement)
            return self.rows.get(statement.get_final_froms()[0].name)

        self.mock.execute.side_effect = execute
        self.mock.scalar.side_effect = scalar

        def add(row: Any) -> None:
            self.rows[row.__tablename__] = row

        self.mock.add.side_effect = add

        def scalars(statement: Any) -> Any:
            result = Mock()
            result.one_or_none.return_value = scalar(statement)
            return result

        self.mock.scalars.side_effect = scalars

    def enroll(self) -> Any:
        return GuardedFirstEnrollment(
            cast(Session, self.mock),
            self.proof,
            self.authority,
            self.permit,
            clock=lambda: self.now,
        ).stage(self.capture, tenant_binding_revision=1, retain_until=NOW + timedelta(days=1))


def test_first_enrollment_stages_exact_admission_lease_proof_and_journal() -> None:
    w = World()
    receipt = w.enroll()
    assert receipt.stage == EnrollmentStage.STAGED
    assert [s.table.name for s in w.writes] == [
        "customer_session_admissions",
        "customer_session_leases",
        "customer_session_challenges",
        "customer_session_operations",
    ]
    admission = w.rows["customer_session_admissions"]
    lease = w.rows["customer_session_leases"]
    assert lease.admission_id == admission.id == receipt.admission_id
    assert lease.id == receipt.lease_id == UUID(w.proof.binding.lease_id)
    assert lease.initial_auth_at == w.proof.authenticated_at
    assert lease.last_interactive_at == w.now
    assert lease.recovery_generation == w.permit.generation
    assert w.rows["customer_session_challenges"].consumed_at == w.now
    assert w.rows["customer_session_operations"].fingerprint == w.proof.fingerprint
    assert w.rows["audit_log"].actor_id == w.proof.context.actor_id
    assert w.rows["audit_log"].action == "customer_session.enrolled"
    assert "ON CONFLICT" in str(w.writes[0]) and "DO NOTHING" in str(w.writes[0])
    w.mock.commit.assert_not_called()
    w.mock.begin.assert_not_called()


def test_exact_proof_replay_does_not_recreate_or_touch_session() -> None:
    w = World()
    original = w.enroll()
    writes = len(w.writes)
    old_activity = w.rows["customer_session_leases"].last_interactive_at
    w.now += timedelta(seconds=3)
    replay = w.enroll()
    assert replay.stage == EnrollmentStage.REPLAY
    assert replay.lease_id == original.lease_id and replay.admission_id == original.admission_id
    assert (
        len(w.writes) == writes
        and w.rows["customer_session_leases"].last_interactive_at == old_activity
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("revoked", True),
        ("deleted_at", NOW),
        ("auth_generation", 2),
        ("actor_id", uuid4()),
        ("latest_full_auth_at", NOW + timedelta(seconds=1)),
    ],
)
def test_retained_admission_never_reset(field: str, value: Any) -> None:
    w = World()
    w.enroll()
    setattr(w.rows["customer_session_admissions"], field, value)
    writes = len(w.writes)
    with pytest.raises((ValueError, RuntimeError)):
        w.enroll()
    assert len(w.writes) == writes


@pytest.mark.parametrize(
    "fault",
    [
        "new-lease",
        "new-proof",
        "new-nonce",
        "revoked-lease",
        "consumed-marker-missing",
        "changed-caps",
    ],
)
def test_existing_enrollment_cannot_be_bypassed_with_new_identifiers(fault: str) -> None:
    w = World()
    w.enroll()
    writes = len(w.writes)
    if fault == "new-lease":
        w.proof = replace(w.proof, binding=replace(w.proof.binding, lease_id=str(uuid4())))
        w.authority.current.return_value = replace(
            w.authority.current.return_value, binding=w.proof.binding
        )
    elif fault == "new-proof":
        w.proof = replace(w.proof, proof_id=uuid4())
    elif fault == "new-nonce":
        w.proof = replace(w.proof, nonce_digest="b" * 64)
    elif fault == "revoked-lease":
        w.rows["customer_session_leases"].revoked = True
        w.rows["customer_session_leases"].terminal_reason = "revoked"
    elif fault == "consumed-marker-missing":
        w.rows["customer_session_challenges"].consumed_at = None
    else:
        w.authority.current.return_value = replace(
            w.authority.current.return_value, limits=(defaults(SessionRole.ADMIN),)
        )
    with pytest.raises((ValueError, RuntimeError)):
        w.enroll()
    assert len(w.writes) == writes


@pytest.mark.parametrize("write_index", range(4))
def test_proof_expiry_after_each_blocking_write_refuses_publication(write_index: int) -> None:
    w = World()
    original = w.mock.execute.side_effect

    def delayed(statement: Any) -> Any:
        result = original(statement)
        if len(w.writes) == write_index + 1:
            w.now = w.proof.valid_until
        return result

    w.mock.execute.side_effect = delayed
    with pytest.raises(ValueError, match="expired"):
        w.enroll()
    w.mock.commit.assert_not_called()
    assert len(w.writes) == write_index + 1


def test_clock_regression_after_sql_refused() -> None:
    w = World()
    original = w.mock.execute.side_effect

    def backwards(statement: Any) -> Any:
        result = original(statement)
        w.now -= timedelta(microseconds=1)
        return result

    w.mock.execute.side_effect = backwards
    with pytest.raises(RuntimeError, match="clock unavailable"):
        w.enroll()


def test_held_recovery_permit_is_required() -> None:
    w = World()
    w.authority.assert_recovery.side_effect = ValueError("different recovery permit")
    with pytest.raises(ValueError, match="different recovery permit"):
        w.enroll()
    w.mock.execute.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"authenticated_at": NOW - timedelta(seconds=1)},
        {"authenticated_at": NOW + timedelta(microseconds=1)},
        {"authenticated_at": NOW + timedelta(seconds=2)},
        {"challenge_started_at": NOW + timedelta(seconds=2)},
        {"valid_until": NOW + timedelta(seconds=62)},
        {"nonce_digest": "invalid"},
        {"proof_id": UUID(int=0)},
        {"verified_at": NOW.replace(tzinfo=None)},
    ],
)
def test_invalid_or_silent_old_auth_event_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        replace(proof(), **changes)


def test_signed_second_precision_challenge_boundary_is_explicit() -> None:
    candidate = proof()
    assert candidate.authenticated_at < candidate.challenge_started_at
    candidate.check_at(candidate.verified_at)
    with pytest.raises(ValueError):
        candidate.check_at(candidate.valid_until)


@pytest.mark.parametrize("field,value", [("actor_id", "other"), ("action", "other"), ("after", {})])
def test_replayed_enrollment_requires_matching_security_audit(field: str, value: Any) -> None:
    w = World()
    w.enroll()
    writes = len(w.writes)
    setattr(w.rows["audit_log"], field, value)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        w.enroll()
    assert len(w.writes) == writes


def test_audit_failure_propagates_without_commit() -> None:
    w = World()
    w.mock.add.side_effect = RuntimeError("synthetic audit failure")
    with pytest.raises(RuntimeError, match="synthetic audit failure"):
        w.enroll()
    w.mock.commit.assert_not_called()


@pytest.mark.parametrize(
    "consumed_at",
    [NOW - timedelta(seconds=1), NOW + timedelta(seconds=10), NOW + timedelta(seconds=31)],
)
def test_replayed_proof_consumption_time_must_be_valid_and_not_future(
    consumed_at: datetime,
) -> None:
    w = World()
    w.enroll()
    w.rows["customer_session_challenges"].consumed_at = consumed_at
    with pytest.raises(RuntimeError):
        w.enroll()


@pytest.mark.parametrize("field,value", [("acr", "9"), ("acr", None), ("email_verified", False)])
def test_missing_verified_mail_or_known_assurance_refused_before_sql(
    field: str, value: Any
) -> None:
    w = World()
    w.proof = replace(w.proof, user=replace(w.proof.user, **{field: value}))
    with pytest.raises(ApiError):
        w.enroll()
    w.mock.execute.assert_not_called()


def test_customer_admin_enrollment_requires_existing_level_two_assurance() -> None:
    w = World()
    w.authority.assert_login_user.return_value = SessionRole.ADMIN
    w.proof = replace(
        w.proof, user=replace(w.proof.user, roles=frozenset({SessionRole.ADMIN.value}))
    )
    w.authority.current.return_value = replace(
        w.authority.current.return_value, limits=(defaults(SessionRole.ADMIN),)
    )
    with pytest.raises(ApiError):
        w.enroll()
    w.mock.execute.assert_not_called()
    w.proof = replace(w.proof, user=replace(w.proof.user, acr="2"))
    assert w.enroll().stage == EnrollmentStage.STAGED


def test_verifier_receipt_cannot_outlive_its_signed_source_credential() -> None:
    candidate = proof()
    with pytest.raises(ValueError):
        replace(candidate, source_expires_at=NOW + timedelta(seconds=30))
    bounded = replace(candidate, source_expires_at=candidate.valid_until)
    with pytest.raises(ValueError):
        bounded.check_at(bounded.source_expires_at)


def test_verified_role_and_source_expiry_changes_alter_proof_identity() -> None:
    candidate = proof()
    other_roles = replace(candidate, user=replace(candidate.user, roles=frozenset({"sbam-admin"})))
    other_expiry = replace(candidate, source_expires_at=NOW + timedelta(minutes=4))
    assert len({candidate.fingerprint, other_roles.fingerprint, other_expiry.fingerprint}) == 3


def test_exact_replay_does_not_require_update_privilege_on_marker_or_journal() -> None:
    w = World()
    w.enroll()
    w.reads.clear()
    w.enroll()
    queries = {q.get_final_froms()[0].name: q for q in w.reads}
    assert queries["customer_session_admissions"]._for_update_arg is not None
    assert queries["customer_session_leases"]._for_update_arg is not None
    assert queries["customer_session_challenges"]._for_update_arg is None
    assert queries["customer_session_operations"]._for_update_arg is None


# Replacement reuses the same mocked SQL/audit world; actual PG coverage is separate.
def _replacement_world() -> tuple[World, Any, Any]:
    from sbam_api.identity.repositories.reauthentication import ReplacementTarget

    w = World()
    first = w.enroll()
    old = w.rows["customer_session_leases"]
    target = ReplacementTarget(first.admission_id, first.lease_id, 1, 1)
    w.proof = replace(
        w.proof,
        binding=replace(w.proof.binding, lease_id=str(uuid4())),
        proof_id=uuid4(),
        nonce_digest="b" * 64,
        authenticated_at=NOW + timedelta(seconds=10),
        challenge_started_at=NOW + timedelta(seconds=9),
        verified_at=NOW + timedelta(seconds=11),
        valid_until=NOW + timedelta(seconds=39),
        user=replace(w.proof.user, auth_time=int((NOW + timedelta(seconds=10)).timestamp())),
    )
    w.now = NOW + timedelta(seconds=12)
    w.authority.current.return_value = replace(
        w.authority.current.return_value, binding=w.proof.binding
    )
    original_execute = w.mock.execute.side_effect

    def execute(statement: Any) -> Any:
        if statement.is_update:
            w.writes.append(statement)
            row = w.rows[statement.table.name]
            for key, value in statement.compile().params.items():
                if key in statement.table.columns:
                    setattr(row, key, value)
            result = Mock(spec=CursorResult)
            result.rowcount = 1
            return result
        return original_execute(statement)

    w.mock.execute.side_effect = execute
    original_scalars = w.mock.scalars.side_effect
    w.mock.scalars.side_effect = lambda statement: (
        [old]
        if statement.get_final_froms()[0].name == "customer_session_leases"
        else original_scalars(statement)
    )
    return w, target, old


def _replace_session(w: World, target: Any) -> Any:
    from sbam_api.identity.repositories.reauthentication import GuardedReauthentication

    return GuardedReauthentication(
        cast(Session, w.mock),
        w.proof,
        w.authority,
        w.permit,
        clock=lambda: w.now,
    ).stage(target, w.capture, tenant_binding_revision=1, retain_until=NOW + timedelta(days=1))


def test_full_reauthentication_advances_once_without_rewriting_old_lease() -> None:
    w, target, old = _replacement_world()
    previous = dict(old.__dict__)
    result = _replace_session(w, target)
    assert result.stage == EnrollmentStage.STAGED
    assert w.rows["customer_session_admissions"].auth_generation == 2
    assert w.rows["customer_session_leases"].auth_generation == 2
    assert old.__dict__ == previous
    assert w.rows["customer_session_challenges"].prior_generation == 1
    assert w.rows["audit_log"].action == "customer_session.reauthenticated"
    w.mock.commit.assert_not_called()
    w.mock.begin.assert_not_called()
    count = len(w.writes)
    replay = _replace_session(w, target)
    assert replay.stage == EnrollmentStage.REPLAY and replay.lease_id == result.lease_id
    assert len(w.writes) == count


@pytest.mark.parametrize(
    "fault", ["generation", "revision", "lease", "identity", "stepup", "clock", "bound"]
)
def test_reauthentication_rejects_stale_target_or_nonadvancing_proof(fault: str) -> None:
    w, target, old = _replacement_world()
    if fault == "generation":
        target = replace(target, generation=3)
    elif fault == "revision":
        target = replace(target, revision=3)
    elif fault == "lease":
        target = replace(target, previous_lease_id=uuid4())
    elif fault == "identity":
        w.capture = replace(w.capture, principal_id=uuid4())
    elif fault == "clock":
        old.observed_at = w.now + timedelta(seconds=1)
    elif fault == "stepup":
        old.step_up_at = w.proof.authenticated_at
        old.observed_at = old.step_up_at
    else:
        w.mock.scalars.side_effect = lambda statement: [old] * 65
    count = len(w.writes)
    with pytest.raises((ValueError, RuntimeError)):
        _replace_session(w, target)
    assert len(w.writes) == count


def test_reauthentication_refreshes_captured_epochs_but_preserves_identity() -> None:
    w, target, old = _replacement_world()
    admission = w.rows["customer_session_admissions"]
    original_ids = (admission.principal_id, admission.issuer_id, admission.family_id)
    w.capture = replace(w.capture, principal_epoch=2, family_generation=2)
    admission.revoked, admission.terminal_reason = True, "revoked"
    _replace_session(w, target)
    assert admission.principal_security_epoch == 2 and admission.family_generation == 2
    assert not admission.revoked and admission.terminal_reason is None
    assert (admission.principal_id, admission.issuer_id, admission.family_id) == original_ids
    assert old.auth_generation == 1


@pytest.mark.parametrize(
    "field,value", [("generation", True), ("revision", 0), ("admission_id", UUID(int=0))]
)
def test_reauthentication_target_requires_exact_positive_identity(field: str, value: Any) -> None:
    from sbam_api.identity.repositories.reauthentication import ReplacementTarget

    target = ReplacementTarget(uuid4(), uuid4(), 1, 1)
    with pytest.raises(ValueError):
        replace(target, **{field: value})


def test_enrollment_replay_refuses_stored_observed_clock_regression() -> None:
    w = World()
    w.enroll()
    w.rows["customer_session_leases"].observed_at = w.now + timedelta(seconds=1)
    with pytest.raises(RuntimeError):
        w.enroll()


def _step_up_world() -> tuple[World, Any, Any]:
    from sbam_api.identity.repositories.step_up import StepUpTarget

    w, target, old = _replacement_world()
    w.proof = replace(
        w.proof,
        binding=replace(w.proof.binding, lease_id=str(old.id)),
        user=replace(w.proof.user, acr="2"),
    )
    w.authority.current.return_value = replace(
        w.authority.current.return_value, binding=w.proof.binding
    )
    return w, StepUpTarget(target, 1), old


def _step_up(w: World, target: Any) -> Any:
    from sbam_api.identity.repositories.step_up import GuardedStepUp

    return GuardedStepUp(
        cast(Session, w.mock),
        w.proof,
        w.authority,
        w.permit,
        clock=lambda: w.now,
    ).stage(target, retain_until=NOW + timedelta(days=1))


def test_step_up_consumes_mfa_once_without_renewing_idle_absolute_or_generation() -> None:
    w, target, lease = _step_up_world()
    anchors = (lease.initial_auth_at, lease.last_interactive_at, lease.auth_generation)
    result = _step_up(w, target)
    assert result.stage == EnrollmentStage.STAGED and result.lease_id == lease.id
    assert (lease.initial_auth_at, lease.last_interactive_at, lease.auth_generation) == anchors
    assert lease.step_up_at == w.proof.authenticated_at and lease.row_version == 2
    assert w.rows["customer_session_admissions"].auth_generation == 1
    assert w.rows["audit_log"].action == "customer_session.step_up"
    assert w.rows["customer_session_challenges"].consumed_at == w.now
    count = len(w.writes)
    assert _step_up(w, target).stage == EnrollmentStage.REPLAY
    assert len(w.writes) == count
    w.mock.commit.assert_not_called()
    w.mock.begin.assert_not_called()


@pytest.mark.parametrize(
    "fault", ["acr", "revoked", "generation", "revision", "recovery", "clock", "not-new", "binding"]
)
def test_step_up_rejects_insufficient_proof_or_stale_security_state(fault: str) -> None:
    w, target, lease = _step_up_world()
    if fault == "acr":
        w.proof = replace(w.proof, user=replace(w.proof.user, acr="1"))
    elif fault == "revoked":
        lease.revoked, lease.terminal_reason = True, "revoked"
    elif fault == "generation":
        lease.auth_generation = 2
    elif fault == "revision":
        target = replace(target, lease_revision=3)
    elif fault == "recovery":
        lease.recovery_generation = 2
    elif fault == "clock":
        lease.observed_at = w.now + timedelta(seconds=1)
    elif fault == "not-new":
        lease.step_up_at = w.proof.authenticated_at
        lease.observed_at = lease.step_up_at
    else:
        w.proof = replace(w.proof, binding=replace(w.proof.binding, lease_id=str(uuid4())))
    count = len(w.writes)
    with pytest.raises((ValueError, RuntimeError, ApiError)):
        _step_up(w, target)
    assert len(w.writes) == count


def test_step_up_tightens_caps_without_mutating_auth_anchor() -> None:
    w, target, lease = _step_up_world()
    w.authority.current.return_value = replace(
        w.authority.current.return_value, limits=(defaults(SessionRole.ADMIN),)
    )
    result = _step_up(w, target)
    assert result.expires_at == lease.last_interactive_at + defaults(SessionRole.ADMIN).idle
    assert lease.absolute_seconds == 28800 and lease.idle_seconds == 600
    assert lease.initial_auth_at == NOW


def test_step_up_replay_different_ceremony_never_reuses_assurance() -> None:
    w, target, _ = _step_up_world()
    _step_up(w, target)
    w.proof = replace(w.proof, proof_id=uuid4())
    count = len(w.writes)
    with pytest.raises((RuntimeError, ValueError)):
        _step_up(w, target)
    assert len(w.writes) == count
