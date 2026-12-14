"""Stage first enrollment under existing current authority; no commit or activation.

Existing admissions/tombstones are never upsert-reset. New full ceremonies after first
admission require the separate challenge/generation-replacement path, not this writer.
"""

from collections.abc import Callable
from datetime import datetime
from typing import TypeVar
from uuid import UUID

from sqlalchemy import Select, insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from sbam_api.audit import repository as audit_repository
from sbam_api.core.ids import uuid7
from sbam_api.db.repository import TenantContext, TenantScopedRepository
from sbam_api.identity.enrollment import EnrollmentReceipt, EnrollmentStage, FullAuthenticationProof
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSessionChallenge,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sbam_api.identity.session_policy import Activity, Limits, evaluate, strictest
from sbam_api.identity.session_sql import decode_journal, decode_snapshot
from sbam_api.identity.session_transactions import Outcome, RecoveryPermit

T = TypeVar("T")


class EnrollmentUnavailableError(RuntimeError):
    """Fixed internal refusal. The root owner must rollback any staged work."""


class _Admissions(TenantScopedRepository[CustomerAdmission]):
    model = CustomerAdmission


class _Leases(TenantScopedRepository[CustomerSessionLease]):
    model = CustomerSessionLease


class _Challenges(TenantScopedRepository[CustomerSessionChallenge]):
    model = CustomerSessionChallenge


class _Operations(TenantScopedRepository[CustomerSessionOperation]):
    model = CustomerSessionOperation


class _GuardedEnrollment:
    def __init__(
        self,
        session: Session,
        proof: FullAuthenticationProof,
        authority: CustomerAuthorityGuard,
        permit: RecoveryPermit,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._session, self._proof, self._authority, self._clock = session, proof, authority, clock
        self._permit = permit
        self._root, self._bind = session.get_transaction(), session.get_bind()
        self._last: datetime | None = None
        self._used = False
        self._check()
        scope = TenantContext(UUID(proof.context.tenant_id))
        self._admissions, self._leases = _Admissions(session, scope), _Leases(session, scope)
        self._challenges, self._operations = (
            _Challenges(session, scope),
            _Operations(session, scope),
        )
        self._scope_key = (
            "tenant"
            if proof.context.project_id is None
            else "project:" + str(UUID(proof.context.project_id))
        )

    def _check(self) -> datetime:
        session = self._session
        if (
            self._root is None
            or session.get_transaction() is not self._root
            or not session.in_transaction()
            or session.in_nested_transaction()
            or not session.is_active
            or session.get_bind() is not self._bind
            or self._bind.dialect.name != "postgresql"
            or session.info.get("tenant_id") != UUID(self._proof.context.tenant_id)
            or session.info.get("rls_bypass")
            or session.new
            or session.dirty
            or session.deleted
            or any(
                session.get_bind(mapper=m) is not self._bind
                for m in (
                    CustomerAdmission,
                    CustomerSessionLease,
                    CustomerSessionChallenge,
                    CustomerSessionOperation,
                )
            )
        ):
            raise EnrollmentUnavailableError("enrollment guarded transaction unavailable")
        self._authority.assert_recovery(session, self._proof.context, self._permit)
        now = self._proof.check_at(self._clock())
        role = self._authority.assert_login_user(session, self._proof.context, self._proof.user)
        self._proof.assert_role_assurance(role, now)
        if self._last is not None and now < self._last:
            raise EnrollmentUnavailableError("enrollment clock unavailable")
        self._last = now
        return now

    def _read(self, query: Select[tuple[T]], *, lock: bool = True) -> T | None:
        self._check()
        with self._session.no_autoflush:
            selected = query.with_for_update() if lock else query
            row = self._session.scalar(selected.execution_options(populate_existing=True))
        self._check()
        return row

    def _stage_lineage(
        self,
        admission: CustomerAdmission,
        *,
        now: datetime,
        limits: Limits,
        retain_until: datetime,
        prior_generation: int,
        operation_id: str,
        fingerprint: str,
        action: str,
    ) -> EnrollmentReceipt:
        proof, session = self._proof, self._session
        tenant, actor = UUID(proof.context.tenant_id), UUID(proof.context.actor_id)
        lease_id = UUID(proof.binding.lease_id)
        expiry = min(proof.authenticated_at + limits.absolute, now + limits.idle)
        session.execute(
            insert(CustomerSessionLease).values(
                id=lease_id,
                tenant_id=tenant,
                actor_id=actor,
                admission_id=admission.id,
                project_id=UUID(proof.context.project_id) if proof.context.project_id else None,
                context_key=self._scope_key,
                client_id=proof.binding.client_id,
                auth_generation=admission.auth_generation,
                grant_epoch=proof.binding.grant_version,
                deployment_id=self._permit.deployment_id,
                recovery_generation=self._permit.generation,
                initial_auth_at=proof.authenticated_at,
                last_interactive_at=now,
                observed_at=now,
                idle_seconds=int(limits.idle.total_seconds()),
                absolute_seconds=int(limits.absolute.total_seconds()),
                token_seconds=int(limits.token.total_seconds()),
                step_up_seconds=int(limits.step_up.total_seconds()),
                revoked=False,
                row_version=1,
                created_at=now,
                updated_at=now,
            )
        )
        self._check()
        session.execute(
            insert(CustomerSessionChallenge).values(
                id=proof.proof_id,
                tenant_id=tenant,
                actor_id=actor,
                admission_id=admission.id,
                prior_generation=prior_generation,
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
                result_revision=1,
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
            action=action,
            entity_type="customer_session",
            entity_id=str(lease_id),
            correlation_id=str(proof.proof_id),
            idempotency_key=operation_id,
            after={
                "admission_id": str(admission.id),
                "auth_generation": admission.auth_generation,
                "client_id": proof.binding.client_id,
            },
        )
        if self._check() >= expiry:
            raise EnrollmentUnavailableError("enrollment lease expired before publication")
        return EnrollmentReceipt(EnrollmentStage.STAGED, admission.id, lease_id, expiry)

    def _replay(
        self,
        admission: CustomerAdmission,
        *,
        operation_id: str | None = None,
        fingerprint: str | None = None,
        prior_generation: int | None = None,
        action: str = "customer_session.enrolled",
    ) -> EnrollmentReceipt:
        proof = self._proof
        operation_id = operation_id or proof.operation_id
        fingerprint = fingerprint or proof.fingerprint
        prior_generation = (
            admission.auth_generation if prior_generation is None else prior_generation
        )
        actor = UUID(proof.context.actor_id)
        lease = self._read(
            self._leases._scoped(include_deleted=True).where(
                CustomerSessionLease.actor_id == actor,
                CustomerSessionLease.admission_id == admission.id,
                CustomerSessionLease.auth_generation == admission.auth_generation,
                CustomerSessionLease.client_id == proof.binding.client_id,
                CustomerSessionLease.context_key == self._scope_key,
            )
        )
        # Admission and lease guards already serialize participating challenge writers.
        # A consumed marker and immutable journal replay must not require UPDATE rights.
        challenge = self._read(
            self._challenges._scoped(include_deleted=True).where(
                CustomerSessionChallenge.actor_id == actor,
                CustomerSessionChallenge.id == proof.proof_id,
                CustomerSessionChallenge.admission_id == admission.id,
            ),
            lock=False,
        )
        journal_row = self._read(
            self._operations._scoped(include_deleted=True).where(
                CustomerSessionOperation.actor_id == actor,
                CustomerSessionOperation.operation_id == operation_id,
            ),
            lock=False,
        )
        if lease is None or challenge is None or journal_row is None:
            raise EnrollmentUnavailableError("retained enrollment proof unavailable")
        journal = decode_journal(journal_row, proof.context, operation_id)
        state = decode_snapshot(admission, lease, proof.context)
        current = self._authority.current()
        observed = self._check()
        decision = evaluate(
            state.lease,
            current_binding=current.binding,
            current_limits=current.limits,
            now=observed,
            activity=Activity.BACKGROUND,
        )
        if (
            journal.fingerprint != fingerprint
            or journal.result.reason != "allowed"
            or journal.result.outcome != Outcome.REPLAY
            or observed < state.observed_at
            or state.lease.binding != proof.binding
            or decision.denial is not None
            or decision.effective_limits != state.lease.limits
            or challenge.id != proof.proof_id
            or challenge.deleted_at is not None
            or challenge.consumed_at is None
            or challenge.consumed_at < challenge.started_at
            or challenge.consumed_at >= challenge.expires_at
            or challenge.consumed_at > observed
            or challenge.nonce_digest != proof.nonce_digest
            or challenge.client_id != proof.binding.client_id
            or challenge.context_key != self._scope_key
            or challenge.prior_generation != prior_generation
            or challenge.started_at != proof.challenge_started_at
            or challenge.expires_at != proof.valid_until
        ):
            raise EnrollmentUnavailableError("retained enrollment cannot be reset")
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
            or audit.action != action
            or audit.correlation_id != str(proof.proof_id)
            or audit.after
            != {
                "admission_id": str(admission.id),
                "auth_generation": admission.auth_generation,
                "client_id": proof.binding.client_id,
            }
        ):
            raise EnrollmentUnavailableError("retained enrollment audit unavailable")
        return EnrollmentReceipt(
            EnrollmentStage.REPLAY, admission.id, lease.id, decision.expires_at
        )


class GuardedFirstEnrollment(_GuardedEnrollment):
    def stage(
        self, capture: CentralCapture, *, tenant_binding_revision: int, retain_until: datetime
    ) -> EnrollmentReceipt:
        if self._used:
            raise EnrollmentUnavailableError("enrollment already attempted")
        self._used = True
        if type(tenant_binding_revision) is not int or tenant_binding_revision < 1:
            raise EnrollmentUnavailableError("enrollment capture unavailable")
        proof, session = self._proof, self._session
        now = self._check()
        current = self._authority.current()
        if current.context != proof.context or current.binding != proof.binding:
            raise EnrollmentUnavailableError("enrollment current binding unavailable")
        limits = strictest(current.limits)
        if (
            not isinstance(retain_until, datetime)
            or retain_until.utcoffset() is None
            or retain_until < max(proof.valid_until, proof.authenticated_at + limits.absolute, now)
            or now >= proof.authenticated_at + limits.absolute
            or any(
                not value.total_seconds().is_integer()
                for value in (limits.idle, limits.absolute, limits.token, limits.step_up)
            )
        ):
            raise EnrollmentUnavailableError("enrollment retention or policy unavailable")
        tenant, actor = UUID(proof.context.tenant_id), UUID(proof.context.actor_id)
        proposed = CustomerAdmission(
            id=uuid7(),
            tenant_id=tenant,
            actor_id=actor,
            principal_id=capture.principal_id,
            issuer_id=capture.issuer_id,
            family_id=capture.family_id,
            principal_security_epoch=capture.principal_epoch,
            family_generation=capture.family_generation,
            tenant_binding_revision=tenant_binding_revision,
            issuer=proof.binding.issuer,
            subject=proof.binding.subject,
            keycloak_sid=proof.binding.keycloak_sid,
            auth_generation=1,
            latest_full_auth_at=proof.authenticated_at,
            revoked=False,
            deny_until=retain_until,
        )
        self._authority.assert_admission(session, proof.context, proposed)
        query = self._admissions._scoped(include_deleted=True).where(
            CustomerAdmission.issuer == proof.binding.issuer,
            CustomerAdmission.subject == proof.binding.subject,
            CustomerAdmission.keycloak_sid == proof.binding.keycloak_sid,
        )
        admission = self._read(query)
        inserted = None
        if admission is None:
            values = {
                c.name: getattr(proposed, c.name)
                for c in CustomerAdmission.__table__.columns
                if c.name
                not in {
                    "created_at",
                    "updated_at",
                    "created_by",
                    "row_version",
                    "deleted_at",
                    "terminal_reason",
                }
            }
            values.update(created_at=now, updated_at=now, row_version=1)
            inserted = session.execute(
                pg_insert(CustomerAdmission)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=["tenant_id", "issuer", "subject", "keycloak_sid"]
                )
                .returning(CustomerAdmission.id)
            ).scalar_one_or_none()
            self._check()
            admission = self._read(query)
        if admission is None:
            raise EnrollmentUnavailableError("enrollment admission unavailable")
        self._authority.assert_admission(session, proof.context, admission)
        if (
            admission.actor_id != actor
            or admission.deleted_at is not None
            or admission.revoked
            or admission.auth_generation != 1
            or admission.latest_full_auth_at != proof.authenticated_at
        ):
            raise EnrollmentUnavailableError(
                "retained enrollment requires explicit reauthentication"
            )
        if inserted is None:
            return self._replay(admission)
        return self._stage_lineage(
            admission,
            now=now,
            limits=limits,
            retain_until=retain_until,
            prior_generation=1,
            operation_id=proof.operation_id,
            fingerprint=proof.fingerprint,
            action="customer_session.enrolled",
        )
