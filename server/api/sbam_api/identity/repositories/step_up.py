"""Stage fresh MFA assurance on an existing live lease; never renew its lifetime.

The trusted verifier/ceremony owner is external to this module. The root owner must
commit all security evidence with final fences before reporting step-up success.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import insert, update
from sqlalchemy.engine import CursorResult

from sbam_api.audit import repository as audit_repository
from sbam_api.identity.assurance import require_assurance
from sbam_api.identity.enrollment import EnrollmentReceipt, EnrollmentStage
from sbam_api.identity.repositories.enrollment import EnrollmentUnavailableError, _GuardedEnrollment
from sbam_api.identity.repositories.reauthentication import ReplacementTarget
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSessionChallenge,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sbam_api.identity.session_policy import Activity, Limits, evaluate
from sbam_api.identity.session_sql import decode_journal, decode_snapshot
from sbam_api.identity.session_transactions import Outcome


@dataclass(frozen=True)
class StepUpTarget:
    lineage: ReplacementTarget
    lease_revision: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.lineage, ReplacementTarget)
            or type(self.lease_revision) is not int
            or self.lease_revision < 1
        ):
            raise ValueError("step-up target unavailable")

    def fingerprint(self, proof_fingerprint: str) -> str:
        return hashlib.sha256(
            f"customer-step-up-v1:{self.lineage.fingerprint(proof_fingerprint)}:"
            f"{self.lease_revision}".encode()
        ).hexdigest()


class GuardedStepUp(_GuardedEnrollment):
    def stage(self, target: StepUpTarget, *, retain_until: datetime) -> EnrollmentReceipt:
        if self._used:
            raise EnrollmentUnavailableError("step-up already attempted")
        self._used = True
        proof, session, lineage = self._proof, self._session, target.lineage
        now = self._check()
        require_assurance(proof.user, minimum=2, max_age=300, now=now)
        if UUID(proof.binding.lease_id) != lineage.previous_lease_id:
            raise EnrollmentUnavailableError("step-up lease binding unavailable")
        actor, tenant = UUID(proof.context.actor_id), UUID(proof.context.tenant_id)
        admission = self._read(
            self._admissions._scoped(include_deleted=True).where(
                CustomerAdmission.id == lineage.admission_id,
                CustomerAdmission.actor_id == actor,
            )
        )
        if (
            admission is None
            or admission.deleted_at is not None
            or admission.revoked
            or admission.auth_generation != lineage.generation
            or admission.row_version != lineage.revision
        ):
            raise EnrollmentUnavailableError("step-up admission unavailable")
        self._authority.assert_admission(session, proof.context, admission)
        lease = self._read(
            self._leases._scoped(include_deleted=True).where(
                CustomerSessionLease.id == lineage.previous_lease_id,
                CustomerSessionLease.actor_id == actor,
                CustomerSessionLease.admission_id == admission.id,
            )
        )
        if lease is None:
            raise EnrollmentUnavailableError("step-up lease unavailable")
        expiry, limits = self._active(admission, lease)
        if (
            not isinstance(retain_until, datetime)
            or retain_until.utcoffset() is None
            or retain_until < max(admission.deny_until, expiry, proof.valid_until)
        ):
            raise EnrollmentUnavailableError("step-up retention unavailable")
        operation_id = "stepup:" + str(proof.proof_id)
        fingerprint = target.fingerprint(proof.fingerprint)
        after: dict[str, str | int] = {
            "admission_id": str(admission.id),
            "auth_generation": lineage.generation,
            "lease_revision": target.lease_revision + 1,
        }
        if (
            lease.row_version == target.lease_revision + 1
            and lease.step_up_at == proof.authenticated_at
        ):
            return self._replay_step_up(
                admission,
                lease,
                target,
                operation_id,
                fingerprint,
                after,
            )
        if (
            lease.row_version != target.lease_revision
            or proof.authenticated_at <= (lease.step_up_at or lease.initial_auth_at)
            or proof.challenge_started_at < lease.created_at
        ):
            raise EnrollmentUnavailableError("step-up proof did not advance")
        now = self._check()
        # Active recheck occurs after all lock waits and immediately before mutation.
        self._active(admission, lease)
        changed = session.execute(
            update(CustomerSessionLease)
            .where(
                CustomerSessionLease.tenant_id == tenant,
                CustomerSessionLease.actor_id == actor,
                CustomerSessionLease.id == lease.id,
                CustomerSessionLease.admission_id == admission.id,
                CustomerSessionLease.auth_generation == lineage.generation,
                CustomerSessionLease.row_version == target.lease_revision,
            )
            .values(
                row_version=target.lease_revision + 1,
                step_up_at=proof.authenticated_at,
                observed_at=now,
                updated_at=now,
                idle_seconds=int(limits.idle.total_seconds()),
                absolute_seconds=int(limits.absolute.total_seconds()),
                token_seconds=int(limits.token.total_seconds()),
                step_up_seconds=int(limits.step_up.total_seconds()),
            )
            .execution_options(synchronize_session=False)
        )
        if not isinstance(changed, CursorResult) or changed.rowcount != 1:
            raise EnrollmentUnavailableError("step-up mutation unavailable")
        self._check()
        session.execute(
            insert(CustomerSessionChallenge).values(
                id=proof.proof_id,
                tenant_id=tenant,
                actor_id=actor,
                admission_id=admission.id,
                prior_generation=lineage.generation,
                client_id=proof.binding.client_id,
                context_key=self._scope_key,
                nonce_digest=proof.nonce_digest,
                started_at=proof.challenge_started_at,
                expires_at=proof.valid_until,
                consumed_at=now,
                deny_until=retain_until,
                row_version=1,
                created_at=now,
                updated_at=now,
            )
        )
        self._check()
        session.execute(
            insert(CustomerSessionOperation).values(
                tenant_id=tenant,
                actor_id=actor,
                operation_id=operation_id,
                fingerprint=fingerprint,
                context_key=self._scope_key,
                result_outcome="allow",
                result_reason="allowed",
                result_revision=target.lease_revision + 1,
                result_expires_at=expiry,
                result_idle_seconds=int(limits.idle.total_seconds()),
                result_absolute_seconds=int(limits.absolute.total_seconds()),
                result_token_seconds=int(limits.token.total_seconds()),
                result_step_up_seconds=int(limits.step_up.total_seconds()),
                deny_until=retain_until,
                row_version=1,
                created_at=now,
                updated_at=now,
            )
        )
        self._check()
        audit_repository.record(
            session,
            tenant_id=tenant,
            actor_id=proof.context.actor_id,
            action="customer_session.step_up",
            entity_type="customer_session",
            entity_id=str(lease.id),
            correlation_id=str(proof.proof_id),
            idempotency_key=operation_id,
            after=after,
        )
        fresh = self._read(
            self._leases._scoped().where(
                CustomerSessionLease.id == lease.id,
                CustomerSessionLease.actor_id == actor,
            )
        )
        if fresh is None:
            raise EnrollmentUnavailableError("step-up refreshed lease unavailable")
        self._active(admission, fresh)
        return EnrollmentReceipt(EnrollmentStage.STAGED, admission.id, fresh.id, expiry)

    def _active(
        self, admission: CustomerAdmission, lease: CustomerSessionLease
    ) -> tuple[datetime, Limits]:
        state = decode_snapshot(admission, lease, self._proof.context)
        current, now = self._authority.current(), self._check()
        require_assurance(self._proof.user, minimum=2, max_age=300, now=now)
        decision = evaluate(
            state.lease,
            current_binding=current.binding,
            current_limits=current.limits,
            now=now,
            activity=Activity.BACKGROUND,
        )
        if (
            current.context != self._proof.context
            or current.binding != self._proof.binding
            or state.admission_revoked
            or state.admission_generation != state.lease_generation
            or state.deployment_id != self._permit.deployment_id
            or state.recovery_generation != self._permit.generation
            or now < state.observed_at
            or decision.denial is not None
        ):
            raise EnrollmentUnavailableError("step-up active session unavailable")
        return decision.expires_at, decision.effective_limits

    def _replay_step_up(
        self,
        admission: CustomerAdmission,
        lease: CustomerSessionLease,
        target: StepUpTarget,
        operation_id: str,
        fingerprint: str,
        after: dict[str, str | int],
    ) -> EnrollmentReceipt:
        proof, actor = self._proof, UUID(self._proof.context.actor_id)
        marker = self._read(
            self._challenges._scoped(include_deleted=True).where(
                CustomerSessionChallenge.id == proof.proof_id,
                CustomerSessionChallenge.actor_id == actor,
                CustomerSessionChallenge.admission_id == admission.id,
            ),
            lock=False,
        )
        row = self._read(
            self._operations._scoped(include_deleted=True).where(
                CustomerSessionOperation.actor_id == actor,
                CustomerSessionOperation.operation_id == operation_id,
            ),
            lock=False,
        )
        if marker is None or row is None:
            raise EnrollmentUnavailableError("step-up replay evidence unavailable")
        journal = decode_journal(row, proof.context, operation_id)
        expiry, limits = self._active(admission, lease)
        now = self._check()
        if (
            journal.fingerprint != fingerprint
            or journal.result.outcome != Outcome.REPLAY
            or journal.result.reason != "allowed"
            or journal.result.revision != target.lease_revision + 1
            or journal.result.expires_at != expiry
            or journal.result.effective_limits != limits
            or marker.deleted_at is not None
            or marker.consumed_at is None
            or not marker.started_at <= marker.consumed_at < marker.expires_at
            or marker.consumed_at > now
            or marker.nonce_digest != proof.nonce_digest
            or marker.started_at != proof.challenge_started_at
            or marker.expires_at != proof.valid_until
            or marker.client_id != proof.binding.client_id
            or marker.context_key != self._scope_key
            or marker.prior_generation != target.lineage.generation
        ):
            raise EnrollmentUnavailableError("step-up replay unavailable")
        audit = audit_repository.find_by_key(
            self._session,
            UUID(proof.context.tenant_id),
            "customer_session",
            str(lease.id),
            operation_id,
        )
        self._check()
        if audit is None or (
            audit.actor_id != proof.context.actor_id
            or audit.action != "customer_session.step_up"
            or audit.correlation_id != str(proof.proof_id)
            or audit.after != after
        ):
            raise EnrollmentUnavailableError("step-up replay audit unavailable")
        return EnrollmentReceipt(EnrollmentStage.REPLAY, admission.id, lease.id, expiry)
