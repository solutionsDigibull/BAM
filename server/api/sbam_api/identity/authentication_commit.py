"""One-use commit ownership for trusted authentication staging, without HTTP activation.

Callbacks run SQL only on the adopted root. They must not perform provider RPCs, write
cookies, return lazy ORM values or start/commit another transaction. An uncertain commit
requires journal reconciliation in a fresh guarded root, never automatic restaging.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import Session

from sbam_api.identity.enrollment import EnrollmentReceipt, EnrollmentStage, FullAuthenticationProof
from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard
from sbam_api.identity.session_transactions import Commit, RecoveryPermit


@dataclass(frozen=True)
class AuthenticationCommitReceipt:
    committed: Commit
    staged: EnrollmentReceipt | None = None
    fresh: bool = False
    cleanup_complete: bool = True

    @property
    def published(self) -> bool:
        """An acknowledged fresh stage; still not a business authorization or cookie."""
        return (
            self.committed == Commit.YES
            and self.fresh
            and self.cleanup_complete
            and self.staged is not None
            and self.staged.stage == EnrollmentStage.STAGED
        )


class AuthenticationCommitOwner:
    def __init__(
        self,
        session: Session,
        proof: FullAuthenticationProof,
        authority: CustomerAuthorityGuard,
        permit: RecoveryPermit,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._session, self._proof, self._authority = session, proof, authority
        self._permit, self._clock = permit, clock
        self._root = session.get_transaction()
        self._connection = session.connection() if self._root is not None else None
        self._connection_root = (
            self._connection.get_transaction() if self._connection is not None else None
        )
        self._used = False
        self._allow_commit = False
        self._last: datetime | None = None
        self._ownership_lost = False
        self._cleanup = True
        self._deadline: datetime | None = None

    def _now(self) -> datetime:
        now = self._proof.check_at(self._clock())
        if (
            self._permit.context != self._proof.context
            or not now < self._permit.valid_until <= now + timedelta(seconds=60)
            or (self._last is not None and now < self._last)
        ):
            raise ValueError("authentication publication fence unavailable")
        self._last = now
        return now

    def _check(self) -> datetime:
        session, connection = self._session, self._connection
        if (
            self._root is None
            or connection is None
            or self._connection_root is None
            or session.get_transaction() is not self._root
            or not session.in_transaction()
            or session.in_nested_transaction()
            or not session.is_active
            or connection.closed
            or connection.get_transaction() is not self._connection_root
            or session.connection() is not connection
            or connection.dialect.name != "postgresql"
            or session.info.get("tenant_id") != UUID(self._proof.context.tenant_id)
            or session.info.get("rls_bypass")
        ):
            self._ownership_lost = True
            raise ValueError("authentication publication root unavailable")
        self._authority.assert_recovery(session, self._proof.context, self._permit)
        role = self._authority.assert_login_user(session, self._proof.context, self._proof.user)
        now = self._now()
        self._proof.assert_role_assurance(role, now)
        return now

    def _before_commit(self, session: Session) -> None:
        if session is not self._session or not self._allow_commit:
            raise ValueError("authentication callback cannot commit")
        # Class-level callbacks may have waited or staged more work before this instance
        # listener. Flush that work and judge time only after its blocking SQL returns.
        session.flush()
        if self._deadline is None or self._check() >= self._deadline:
            raise ValueError("authentication expired at commit boundary")

    def _rollback(self) -> None:
        try:
            self._session.rollback()
        except BaseException:
            self._cleanup = False

    def execute(self, stage: Callable[[Session], EnrollmentReceipt]) -> AuthenticationCommitReceipt:
        if self._used:
            return AuthenticationCommitReceipt(Commit.NO, cleanup_complete=self._cleanup)
        self._used = True
        attached = committing = acknowledged = False
        result: AuthenticationCommitReceipt
        try:
            self._check()
            if self._session.new or self._session.dirty or self._session.deleted:
                raise ValueError("authentication publication needs a clean root")
            event.listen(self._session, "before_commit", self._before_commit)
            attached = True
            staged = stage(self._session)
            if (
                not isinstance(staged, EnrollmentReceipt)
                or staged.stage not in (EnrollmentStage.STAGED, EnrollmentStage.REPLAY)
                or not isinstance(staged.admission_id, UUID)
                or not staged.admission_id.int
                or staged.lease_id != UUID(self._proof.binding.lease_id)
                or not isinstance(staged.expires_at, datetime)
                or staged.expires_at.utcoffset() is None
            ):
                raise ValueError("authentication staging receipt unavailable")
            self._check()
            if staged.stage == EnrollmentStage.REPLAY:
                # Retained history is never turned into a new browser publication.
                self._rollback()
                result = AuthenticationCommitReceipt(Commit.NO, staged)
            else:
                self._session.flush()
                if self._check() >= staged.expires_at:
                    raise ValueError("authentication expired before commit")
                self._deadline = staged.expires_at
                self._allow_commit = True
                committing = True
                self._session.commit()
                acknowledged = True
                self._allow_commit = False
                # Locks are gone: perform only local verified-proof/time checks, not a
                # new authority SELECT in an unowned implicit transaction.
                now = self._now()
                result = AuthenticationCommitReceipt(Commit.YES, staged, now < staged.expires_at)
        except Exception:
            self._rollback()
            result = AuthenticationCommitReceipt(
                (
                    Commit.YES
                    if acknowledged
                    else Commit.UNKNOWN
                    if committing or self._ownership_lost
                    else Commit.NO
                ),
                cleanup_complete=self._cleanup,
            )
        except BaseException as error:
            self._rollback()
            if not self._cleanup:
                error.add_note("authentication rollback cleanup uncertain")
            raise
        finally:
            self._allow_commit = False
            if attached:
                try:
                    event.remove(self._session, "before_commit", self._before_commit)
                except BaseException:
                    self._cleanup = False
        if not self._cleanup:
            return AuthenticationCommitReceipt(result.committed, cleanup_complete=False)
        return result
