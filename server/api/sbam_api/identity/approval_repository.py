"""Scope-bound persistence. These helpers never commit or perform remote I/O (#1339)."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Select
from sqlalchemy.orm import Session

from sbam_api.core.conventions import ApiError, not_found
from sbam_api.db.operator_scope import OPERATOR_KEY
from sbam_api.db.repository import TenantContext, TenantScopedRepository
from sbam_api.identity.approval_models import AccountApproval, IdentityRecord


@dataclass(frozen=True)
class InternalOperatorContext:
    """Trusted internal caller, built AFTER operator authorization, never from HTTP input.

    This context is not a grant. A platform repository also requires an active, logged
    db.operator_scope.operator_scope, and may access ONLY NULL-tenant rows.
    """

    actor_id: UUID
    session_id: str

    def __post_init__(self) -> None:
        if not self.session_id:
            raise ValueError("internal operator requires a session")


class IdentityRepository[M: IdentityRecord](TenantScopedRepository[M]):
    def __init__(self, session: Session, ctx: TenantContext | InternalOperatorContext) -> None:
        self.operator = ctx if isinstance(ctx, InternalOperatorContext) else None
        if self.operator is None:
            if not isinstance(ctx, TenantContext):
                raise PermissionError("explicit identity scope required")
            super().__init__(session, ctx)
        else:
            self.session = session
            self._require_operator_scope()

    def _require_operator_scope(self) -> None:
        if not self.session.info.get(OPERATOR_KEY):
            raise PermissionError("internal operator requires active operator scope")

    def _scoped(self, include_deleted: bool = False) -> Select[tuple[M]]:
        if self.operator is None:
            return super()._scoped(include_deleted)
        self._require_operator_scope()
        from sqlalchemy import select  # noqa: TID251 - explicit NULL-scope repository

        query: Select[tuple[M]] = select(self.model).where(self.model.tenant_id.is_(None))
        return query if include_deleted else query.where(self.model.deleted_at.is_(None))

    def _discard_pending(self, entity: M) -> None:
        if entity in self.session:
            self.session.expunge(entity)

    def _check_owned(self, entity: M) -> None:
        try:
            with self.session.no_autoflush:
                if self.operator is None:
                    super()._check_owned(entity)
                else:
                    self._require_operator_scope()
                    if entity.tenant_id is not None:
                        raise not_found()
        except (ApiError, PermissionError):
            self._discard_pending(entity)
            raise

    def add(self, entity: M) -> M:
        self._check_owned(entity)
        if self.operator is None:
            return super().add(entity)
        self.session.add(entity)
        self._flush()
        return entity


class ApprovalRepository(IdentityRepository[AccountApproval]):
    model = AccountApproval

    def _scoped(self, include_deleted: bool = False) -> Select[tuple[AccountApproval]]:
        query = super()._scoped(include_deleted)
        if self.operator is not None:
            query = query.where(
                AccountApproval.actor_id == self.operator.actor_id,
                AccountApproval.session_id == self.operator.session_id,
            )
        return query

    def _check_owned(self, entity: AccountApproval) -> None:
        # Authorization may load expired ownership fields; never autoflush an untrusted
        # mutable change while checking ownership.
        try:
            with self.session.no_autoflush:
                super()._check_owned(entity)
                if self.operator is not None and (
                    entity.actor_id != self.operator.actor_id
                    or entity.session_id != self.operator.session_id
                ):
                    raise not_found()
        except (ApiError, PermissionError):
            # A caught refusal must not leak a foreign pending change through a later
            # flush in this same unit of work. Never touch another session.
            self._discard_pending(entity)
            raise

    def locked(self, approval_id: UUID, actor_id: UUID, session_id: str) -> AccountApproval | None:
        return self.session.scalars(
            self._scoped()
            .where(
                AccountApproval.id == approval_id,
                AccountApproval.actor_id == actor_id,
                AccountApproval.session_id == session_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
