"""Explicit full-login generation replacement in an already guarded root.

No commit, route, JWT verification or cookie publication. All admission/lease writers
must hold the admission first. Old sibling leases remain retained and generation-stale.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.engine import CursorResult

from sbam_api.identity.enrollment import EnrollmentReceipt
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.repositories.enrollment import EnrollmentUnavailableError, _GuardedEnrollment
from sbam_api.identity.session_models import CustomerAdmission, CustomerSessionLease
from sbam_api.identity.session_policy import Lease, replacement_is_fresh, strictest
from sbam_api.identity.session_sql import decode_snapshot


@dataclass(frozen=True)
class ReplacementTarget:
    admission_id: UUID
    previous_lease_id: UUID
    generation: int
    revision: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.admission_id, UUID)
            or not self.admission_id.int
            or not isinstance(self.previous_lease_id, UUID)
            or not self.previous_lease_id.int
            or type(self.generation) is not int
            or self.generation < 1
            or type(self.revision) is not int
            or self.revision < 1
        ):
            raise ValueError("reauthentication target unavailable")

    def fingerprint(self, proof_fingerprint: str) -> str:
        return hashlib.sha256(
            (
                f"full-reauthentication-v1:{self.admission_id}:{self.previous_lease_id}:"
                f"{self.generation}:{self.revision}:{proof_fingerprint}"
            ).encode()
        ).hexdigest()


class GuardedReauthentication(_GuardedEnrollment):
    def stage(
        self,
        target: ReplacementTarget,
        capture: CentralCapture,
        *,
        tenant_binding_revision: int,
        retain_until: datetime,
    ) -> EnrollmentReceipt:
        if self._used:
            raise EnrollmentUnavailableError("reauthentication already attempted")
        self._used = True
        proof, session = self._proof, self._session
        now = self._check()
        authority = self._authority.current()
        if authority.context != proof.context or authority.binding != proof.binding:
            raise EnrollmentUnavailableError("reauthentication current binding unavailable")
        limits = strictest(authority.limits)
        if (
            type(tenant_binding_revision) is not int
            or tenant_binding_revision < 1
            or not isinstance(retain_until, datetime)
            or retain_until.utcoffset() is None
            or retain_until < max(proof.valid_until, proof.authenticated_at + limits.absolute, now)
            or now >= proof.authenticated_at + limits.absolute
            or any(
                not value.total_seconds().is_integer()
                for value in (limits.idle, limits.absolute, limits.token, limits.step_up)
            )
        ):
            raise EnrollmentUnavailableError("reauthentication retention or policy unavailable")
        actor = UUID(proof.context.actor_id)
        admission = self._read(
            self._admissions._scoped(include_deleted=True).where(
                CustomerAdmission.id == target.admission_id,
                CustomerAdmission.actor_id == actor,
                CustomerAdmission.issuer == proof.binding.issuer,
                CustomerAdmission.subject == proof.binding.subject,
                CustomerAdmission.keycloak_sid == proof.binding.keycloak_sid,
            )
        )
        if admission is None or admission.deleted_at is not None:
            raise EnrollmentUnavailableError("reauthentication admission unavailable")
        if (admission.principal_id, admission.issuer_id, admission.family_id) != (
            capture.principal_id,
            capture.issuer_id,
            capture.family_id,
        ):
            raise EnrollmentUnavailableError("reauthentication identity unavailable")
        operation_id = "reauth:" + str(proof.proof_id)
        fingerprint = target.fingerprint(proof.fingerprint)
        if (
            admission.auth_generation == target.generation + 1
            and admission.row_version == target.revision + 1
            and admission.latest_full_auth_at == proof.authenticated_at
            and not admission.revoked
        ):
            self._authority.assert_admission(session, proof.context, admission)
            return self._replay(
                admission,
                operation_id=operation_id,
                fingerprint=fingerprint,
                prior_generation=target.generation,
                action="customer_session.reauthenticated",
            )
        if (
            admission.auth_generation != target.generation
            or admission.row_version != target.revision
            or proof.authenticated_at <= admission.latest_full_auth_at
        ):
            raise EnrollmentUnavailableError("reauthentication generation unavailable")
        # Admission guard serializes every participating lease/challenge writer. Bound
        # this staging path rather than buffering an unbounded number of sibling rows.
        self._check()
        with session.no_autoflush:
            leases = list(
                session.scalars(
                    self._leases._scoped(include_deleted=True)
                    .where(
                        CustomerSessionLease.actor_id == actor,
                        CustomerSessionLease.admission_id == admission.id,
                        CustomerSessionLease.auth_generation == target.generation,
                    )
                    .order_by(CustomerSessionLease.id)
                    .limit(65)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
        now = self._check()
        if len(leases) > 64:
            raise EnrollmentUnavailableError("reauthentication sibling bound exceeded")
        previous = next((row for row in leases if row.id == target.previous_lease_id), None)
        if previous is None or previous.deleted_at is not None:
            raise EnrollmentUnavailableError("reauthentication previous lease unavailable")
        old = decode_snapshot(admission, previous, proof.context).lease
        candidate = Lease(
            proof.binding,
            now,
            proof.authenticated_at,
            now,
            limits,
        )
        if (
            previous.client_id != proof.binding.client_id
            or previous.context_key != self._scope_key
            or any(
                now
                < max(
                    row.observed_at, row.last_interactive_at, row.step_up_at or row.initial_auth_at
                )
                for row in leases
            )
            or any(
                proof.authenticated_at <= (row.step_up_at or row.initial_auth_at) for row in leases
            )
            or not replacement_is_fresh(
                old, candidate, challenge_started_at=proof.challenge_started_at, now=now
            )
        ):
            raise EnrollmentUnavailableError("reauthentication proof did not advance")
        # Validate fresh captures under held authority without accepting stale captured
        # epochs from the prior admission, and without changing its immutable identity.
        fresh = CustomerAdmission(
            tenant_id=admission.tenant_id,
            actor_id=actor,
            principal_id=admission.principal_id,
            issuer_id=admission.issuer_id,
            family_id=admission.family_id,
            issuer=admission.issuer,
            subject=admission.subject,
            keycloak_sid=admission.keycloak_sid,
            principal_security_epoch=capture.principal_epoch,
            family_generation=capture.family_generation,
            tenant_binding_revision=tenant_binding_revision,
        )
        self._authority.assert_admission(session, proof.context, fresh)
        changed = session.execute(
            update(CustomerAdmission)
            .where(
                CustomerAdmission.tenant_id == UUID(proof.context.tenant_id),
                CustomerAdmission.actor_id == actor,
                CustomerAdmission.id == admission.id,
                CustomerAdmission.auth_generation == target.generation,
                CustomerAdmission.row_version == target.revision,
            )
            .values(
                auth_generation=target.generation + 1,
                row_version=target.revision + 1,
                latest_full_auth_at=proof.authenticated_at,
                principal_security_epoch=capture.principal_epoch,
                family_generation=capture.family_generation,
                tenant_binding_revision=tenant_binding_revision,
                revoked=False,
                terminal_reason=None,
                deny_until=max(admission.deny_until, retain_until),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if not isinstance(changed, CursorResult) or changed.rowcount != 1:
            raise EnrollmentUnavailableError("reauthentication mutation unavailable")
        self._check()
        admission = self._read(
            self._admissions._scoped().where(
                CustomerAdmission.id == target.admission_id,
                CustomerAdmission.actor_id == actor,
            )
        )
        if admission is None:
            raise EnrollmentUnavailableError("reauthentication refreshed admission unavailable")
        self._authority.assert_admission(session, proof.context, admission)
        return self._stage_lineage(
            admission,
            now=self._check(),
            limits=limits,
            retain_until=max(admission.deny_until, retain_until),
            prior_generation=target.generation,
            operation_id=operation_id,
            fingerprint=fingerprint,
            action="customer_session.reauthenticated",
        )
