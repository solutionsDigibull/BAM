"""Customer authority locks joined to an existing central root; disabled adapter layer.

No operator authority, enrollment, transaction commit or remote I/O. Actual security epoch
writers, production roles and joined command persistence must be installed before use.
"""

from typing import TypeVar
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.db.repository import TenantContext, TenantScopedRepository
from sbam_api.identity.central_models import TenantPrincipalBinding
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.repositories.central import CentralCapture, CentralIdentityGuard
from sbam_api.identity.session_models import CustomerAdmission, CustomerSecurityEpoch
from sbam_api.identity.session_policy import Binding, SessionRole, defaults
from sbam_api.identity.session_transactions import CurrentAuthority, CustomerContext, RecoveryPermit
from sbam_api.projects.models import Project, ProjectMember

T = TypeVar("T")
MODELS = (Tenant, Project, User, TenantPrincipalBinding, CustomerSecurityEpoch, ProjectMember)


class CustomerAuthorityUnavailableError(RuntimeError):
    """Fixed scope denial; caller owns rollback and denial journaling."""


class _Users(TenantScopedRepository[User]):
    model = User


class _Projects(TenantScopedRepository[Project]):
    model = Project


class _Epochs(TenantScopedRepository[CustomerSecurityEpoch]):
    model = CustomerSecurityEpoch


class _Members(TenantScopedRepository[ProjectMember]):
    model = ProjectMember


class CustomerAuthorityGuard:
    def __init__(
        self,
        session: Session,
        context: CustomerContext,
        binding: Binding,
        capture: CentralCapture,
        central: CentralIdentityGuard,
        *,
        tenant_binding_revision: int,
        verified_token_roles: frozenset[str],
        required_role: SessionRole,
    ) -> None:
        self._session, self._context = session, context
        self._binding, self._capture, self._central = binding, capture, central
        self._tenant_binding_revision = tenant_binding_revision
        self._required_role, self._verified_roles = required_role, verified_token_roles
        self._transaction, self._bind = session.get_transaction(), session.get_bind()
        self._closed, self._held = False, False
        if (
            required_role not in (SessionRole.FDE, SessionRole.ADMIN, SessionRole.ANY)
            or not isinstance(required_role, SessionRole)
            or not isinstance(verified_token_roles, frozenset)
            or (
                not (
                    SessionRole.FDE.value in verified_token_roles
                    or SessionRole.ADMIN.value in verified_token_roles
                )
                if required_role is SessionRole.ANY
                else required_role.value not in verified_token_roles
            )
            or type(tenant_binding_revision) is not int
            or tenant_binding_revision < 1
        ):
            raise CustomerAuthorityUnavailableError("customer authority unavailable")
        tenant, actor = UUID(context.tenant_id), UUID(context.actor_id)
        self._check()
        scope = TenantContext(tenant)
        users, projects = _Users(session, scope), _Projects(session, scope)
        epochs, members = _Epochs(session, scope), _Members(session, scope)
        tenant_row = self._read(select(Tenant).where(Tenant.id == tenant))
        if tenant_row is None or tenant_row.status != "ACTIVE":
            raise CustomerAuthorityUnavailableError("customer authority unavailable")
        if context.project_id is not None:
            project = self._read(projects._scoped().where(Project.id == UUID(context.project_id)))
            if project is None or project.status != "ACTIVE":
                raise CustomerAuthorityUnavailableError("customer authority unavailable")
        user = self._read(users._scoped().where(User.id == actor))
        if (
            user is None
            or user.status != "ACTIVE"
            or user.keycloak_sub != binding.subject
            or not isinstance(user.portal_roles, list)
            or not all(isinstance(role, str) for role in user.portal_roles)
            or (
                not (
                    SessionRole.FDE.value in user.portal_roles
                    or SessionRole.ADMIN.value in user.portal_roles
                )
                if required_role is SessionRole.ANY
                else required_role.value not in user.portal_roles
            )
        ):
            raise CustomerAuthorityUnavailableError("customer authority unavailable")
        # Deferred UNIQUE(tenant,principal) cannot be replaced by choosing the
        # caller's actor row. Any duplicate retained binding needs adjudication.
        self._check()
        with session.no_autoflush:
            links = list(
                session.scalars(
                    select(TenantPrincipalBinding)
                    .where(
                        TenantPrincipalBinding.tenant_id == tenant,
                        TenantPrincipalBinding.principal_id == capture.principal_id,
                    )
                    .order_by(TenantPrincipalBinding.user_id)
                    .limit(2)
                    .with_for_update(read=True)
                    .execution_options(populate_existing=True)
                )
            )
        self._check()
        if len(links) != 1:
            raise CustomerAuthorityUnavailableError("customer authority unavailable")
        link = links[0]
        if (
            link.user_id != actor
            or link.binding_state != "ACTIVE"
            or link.binding_revision != tenant_binding_revision
        ):
            raise CustomerAuthorityUnavailableError("customer authority unavailable")
        epoch = self._read(epochs._scoped().where(CustomerSecurityEpoch.actor_id == actor))
        if epoch is None or epoch.security_epoch != binding.grant_version:
            raise CustomerAuthorityUnavailableError("customer authority unavailable")
        if context.project_id is not None and required_role is SessionRole.FDE:
            member = self._read(
                members._scoped().where(
                    ProjectMember.project_id == UUID(context.project_id),
                    ProjectMember.user_id == actor,
                )
            )
            if member is None or member.role != "FDE":
                raise CustomerAuthorityUnavailableError("customer authority unavailable")
        effective = verified_token_roles.intersection(user.portal_roles)
        self._limits = tuple(
            defaults(role)
            for role in (SessionRole.FDE, SessionRole.ADMIN)
            if role.value in effective
        )
        self._held = True

    def _structural(self) -> None:
        session = self._session
        if (
            self._closed
            or self._transaction is None
            or session.get_transaction() is not self._transaction
            or not session.in_transaction()
            or session.in_nested_transaction()
            or not session.is_active
            or session.get_bind() is not self._bind
            or session.info.get("tenant_id") != UUID(self._context.tenant_id)
            or session.info.get("rls_bypass")
            or session.new
            or session.dirty
            or session.deleted
            or any(session.get_bind(mapper=model) is not self._bind for model in MODELS)
        ):
            raise CustomerAuthorityUnavailableError("customer authority transaction unavailable")

    def _check(self) -> None:
        self._structural()
        self._central.assert_bound(self._session, self._context, self._binding, self._capture)
        self._structural()

    def _read(self, statement: Select[tuple[T]]) -> T | None:
        self._check()
        with self._session.no_autoflush:
            row = self._session.scalar(
                statement.with_for_update(read=True).execution_options(populate_existing=True)
            )
        self._check()
        return row

    def assert_held(self, session: Session, context: CustomerContext) -> None:
        if session is not self._session or context != self._context or not self._held:
            raise CustomerAuthorityUnavailableError("customer authority scope unavailable")
        self._check()

    def assert_admission(
        self, session: Session, context: CustomerContext, admission: CustomerAdmission
    ) -> None:
        self.assert_held(session, context)
        if (
            admission.tenant_id != UUID(context.tenant_id)
            or admission.actor_id != UUID(context.actor_id)
            or admission.principal_id != self._capture.principal_id
            or admission.issuer_id != self._capture.issuer_id
            or admission.family_id != self._capture.family_id
            or admission.principal_security_epoch != self._capture.principal_epoch
            or admission.family_generation != self._capture.family_generation
            or admission.tenant_binding_revision != self._tenant_binding_revision
            or admission.issuer != self._binding.issuer
            or admission.subject != self._binding.subject
            or admission.keycloak_sid != self._binding.keycloak_sid
        ):
            raise CustomerAuthorityUnavailableError("customer admission authority unavailable")

    def assert_login_user(
        self, session: Session, context: CustomerContext, user: CurrentUser
    ) -> SessionRole:
        self.assert_held(session, context)
        if (
            user.user_id != UUID(context.actor_id)
            or user.tenant_id != UUID(context.tenant_id)
            or user.keycloak_sub != self._binding.subject
            or user.session_id != self._binding.keycloak_sid
            or user.client_id != self._binding.client_id
            or user.roles != self._verified_roles
        ):
            raise CustomerAuthorityUnavailableError("verified login authority unavailable")
        return self._required_role

    def assert_recovery(
        self, session: Session, context: CustomerContext, permit: RecoveryPermit
    ) -> None:
        self.assert_held(session, context)
        self._central.assert_recovery(permit)

    def current(self) -> CurrentAuthority:
        """Current policy input within this root only, never a detached business token."""
        self.assert_held(self._session, self._context)
        return CurrentAuthority(self._context, self._binding, self._limits)

    def close(self) -> None:
        self._closed = True
