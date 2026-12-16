"""Scoped mocked-Session composition tests, not actual PG policy/writer acceptance."""

from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sbam_api.identity.central_models import TenantPrincipalBinding
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.repositories.central import CentralCapture, CentralIdentityGuard
from sbam_api.identity.repositories.customer_authority import (
    CustomerAuthorityGuard,
    CustomerAuthorityUnavailableError,
)
from sbam_api.identity.session_models import CustomerAdmission, CustomerSecurityEpoch
from sbam_api.identity.session_policy import Binding, SessionRole
from sbam_api.identity.session_transactions import CustomerContext
from sbam_api.projects.models import Project, ProjectMember
from sqlalchemy.orm import Session


class World:
    def __init__(self, *, project: bool = False, admin: bool = False) -> None:
        self.context = CustomerContext(
            str(uuid4()), str(uuid4()), str(uuid4()) if project else None
        )
        self.binding = Binding(
            "https://idp.example", "subject", "sid", "lease", "web", self.context.tenant_id, 3
        )
        self.capture = CentralCapture(uuid4(), uuid4(), uuid4(), 1, 1)
        self.role = SessionRole.ADMIN if admin else SessionRole.FDE
        self.roles = frozenset({self.role.value})
        self.mock = Mock(spec=Session)
        self.mock.get_transaction.return_value = object()
        self.mock.in_transaction.return_value = True
        self.mock.in_nested_transaction.return_value = False
        self.mock.is_active = True
        self.mock.get_bind.return_value = SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql")
        )
        self.mock.info = {"tenant_id": UUID(self.context.tenant_id)}
        self.mock.new, self.mock.dirty, self.mock.deleted = (), (), ()
        self.mock.no_autoflush = nullcontext()
        self.central = Mock(spec=CentralIdentityGuard)
        self.tenant = Tenant(status="ACTIVE")
        self.project = Project(status="ACTIVE")
        self.user = User(status="ACTIVE", keycloak_sub="subject", portal_roles=[self.role.value])
        self.link = TenantPrincipalBinding(
            user_id=UUID(self.context.actor_id), binding_state="ACTIVE", binding_revision=2
        )
        self.epoch = CustomerSecurityEpoch(security_epoch=3)
        self.member = ProjectMember(role="FDE")
        self.rows: list[Any] = [self.tenant]
        if project:
            self.rows.append(self.project)
        self.rows += [self.user, self.link, self.epoch]
        if project and not admin:
            self.rows.append(self.member)
        self.statements: list[Any] = []

        def scalar(statement: Any) -> Any:
            self.statements.append(statement)
            return self.rows[len(self.statements) - 1]

        self.mock.scalar.side_effect = scalar

        def scalars(statement: Any) -> list[Any]:
            row = self.mock.scalar(statement)
            return [] if row is None else [row]

        self.mock.scalars.side_effect = scalars

    def guard(self, *, required_role: SessionRole | None = None) -> CustomerAuthorityGuard:
        return CustomerAuthorityGuard(
            cast(Session, self.mock),
            self.context,
            self.binding,
            self.capture,
            self.central,
            tenant_binding_revision=2,
            verified_token_roles=self.roles,
            required_role=self.role if required_role is None else required_role,
        )


@pytest.mark.parametrize(
    "project,admin,queries", [(False, False, 4), (True, False, 6), (True, True, 5)]
)
def test_same_root_guard_order_and_exact_scope(project: bool, admin: bool, queries: int) -> None:
    w = World(project=project, admin=admin)
    guard = w.guard()
    assert guard.current().context == w.context
    assert len(w.statements) == queries
    tables = [s.get_final_froms()[0].name for s in w.statements]
    expected = (
        ["tenants"]
        + (["projects"] if project else [])
        + ["users", "tenant_principal_bindings", "customer_security_epochs"]
    )
    if project and not admin:
        expected += ["project_members"]
    assert tables == expected
    for statement in w.statements:
        assert statement._for_update_arg.read is True
        assert statement.get_execution_options()["populate_existing"] is True
        params = statement.compile().params
        assert UUID(w.context.tenant_id) in params.values()
    w.mock.begin.assert_not_called()
    w.mock.commit.assert_not_called()
    w.central.assert_bound.assert_called_with(w.mock, w.context, w.binding, w.capture)


@pytest.mark.parametrize(
    "row,field,value",
    [
        ("tenant", "status", "SUSPENDED"),
        ("project", "status", "ARCHIVED"),
        ("user", "status", "DEACTIVATED"),
        ("user", "keycloak_sub", "foreign"),
        ("user", "portal_roles", []),
        ("user", "portal_roles", None),
        ("link", "binding_state", "RETIRED"),
        ("link", "binding_revision", 3),
        ("epoch", "security_epoch", 4),
        ("member", "role", "OTHER"),
    ],
)
def test_current_denial_never_uses_cached_role_or_row_version(
    row: str, field: str, value: Any
) -> None:
    w = World(project=True)
    setattr(getattr(w, row), field, value)
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard()
    w.mock.add.assert_not_called()
    w.mock.commit.assert_not_called()


@pytest.mark.parametrize("index", range(6))
def test_missing_authority_row_refuses_without_enrollment(index: int) -> None:
    w = World(project=True)
    w.rows[index] = None
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard()
    assert len(w.statements) == index + 1


@pytest.mark.parametrize("index", range(6))
def test_parent_guard_checked_after_every_wait(index: int) -> None:
    w = World(project=True)
    original = w.mock.scalar.side_effect

    def delayed(statement: Any) -> Any:
        row = original(statement)
        if len(w.statements) == index + 1:
            w.central.assert_bound.side_effect = ValueError("expired parent guard")
        return row

    w.mock.scalar.side_effect = delayed
    with pytest.raises(ValueError, match="expired parent guard"):
        w.guard()
    assert len(w.statements) == index + 1


def test_token_and_database_roles_both_required() -> None:
    w = World()
    w.roles = frozenset({SessionRole.ADMIN.value})
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard()
    w.mock.scalar.assert_not_called()


def test_operator_role_cannot_enter_customer_adapter() -> None:
    w = World()
    w.role = SessionRole.OPERATOR
    w.roles = frozenset({w.role.value})
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard()
    w.mock.scalar.assert_not_called()


@pytest.mark.parametrize("admin", [False, True])
def test_any_role_accepts_whichever_of_fde_or_admin_the_caller_holds(admin: bool) -> None:
    w = World(admin=admin)
    assert w.guard(required_role=SessionRole.ANY).current().context == w.context


def test_any_role_refuses_a_token_with_neither_fde_nor_admin() -> None:
    w = World()
    w.roles = frozenset({SessionRole.OPERATOR.value})
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard(required_role=SessionRole.ANY)
    w.mock.scalar.assert_not_called()


def test_combined_roles_keep_stricter_admin_limits() -> None:
    w = World()
    w.roles = frozenset({SessionRole.FDE.value, SessionRole.ADMIN.value})
    w.user.portal_roles = list(w.roles)
    authority = w.guard().current()
    assert len(authority.limits) == 2
    assert min(limit.absolute.total_seconds() for limit in authority.limits) == 8 * 3600


def test_primary_root_replacement_invalidates_completed_handle() -> None:
    w = World()
    guard = w.guard()
    w.mock.get_transaction.return_value = object()
    with pytest.raises(CustomerAuthorityUnavailableError):
        guard.current()


def test_wrong_session_or_context_cannot_reuse_handle() -> None:
    w = World()
    guard = w.guard()
    with pytest.raises(CustomerAuthorityUnavailableError):
        guard.assert_held(cast(Session, Mock()), w.context)
    with pytest.raises(CustomerAuthorityUnavailableError):
        guard.assert_held(cast(Session, w.mock), CustomerContext(str(uuid4()), str(uuid4())))


def test_parent_callback_cannot_rebind_tenant_bookkeeping() -> None:
    w = World()

    def changed(*args: Any) -> None:
        w.mock.info["tenant_id"] = uuid4()

    w.central.assert_bound.side_effect = changed
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard()
    w.mock.scalar.assert_not_called()


def _admission(w: World) -> CustomerAdmission:
    return CustomerAdmission(
        tenant_id=UUID(w.context.tenant_id),
        actor_id=UUID(w.context.actor_id),
        principal_id=w.capture.principal_id,
        issuer_id=w.capture.issuer_id,
        family_id=w.capture.family_id,
        principal_security_epoch=1,
        family_generation=1,
        tenant_binding_revision=2,
        issuer=w.binding.issuer,
        subject=w.binding.subject,
        keycloak_sid=w.binding.keycloak_sid,
    )


def test_exact_locked_admission_composes_with_current_guard() -> None:
    w = World()
    w.guard().assert_admission(cast(Session, w.mock), w.context, _admission(w))


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", uuid4()),
        ("actor_id", uuid4()),
        ("principal_id", uuid4()),
        ("issuer_id", uuid4()),
        ("family_id", uuid4()),
        ("principal_security_epoch", 2),
        ("family_generation", 2),
        ("tenant_binding_revision", 1),
        ("issuer", "https://foreign.example"),
        ("subject", "foreign"),
        ("keycloak_sid", "foreign"),
    ],
)
def test_stale_or_foreign_admission_cannot_borrow_current_guards(field: str, value: Any) -> None:
    w = World()
    guard, admission = w.guard(), _admission(w)
    setattr(admission, field, value)
    with pytest.raises(CustomerAuthorityUnavailableError, match="admission authority"):
        guard.assert_admission(cast(Session, w.mock), w.context, admission)


@pytest.mark.parametrize("other_state", ["ACTIVE", "PENDING", "RETIRED"])
def test_ambiguous_principal_bindings_require_adjudication(other_state: str) -> None:
    w = World()
    original = w.mock.scalars.side_effect

    def duplicates(statement: Any) -> list[Any]:
        rows = original(statement)
        return [*rows, TenantPrincipalBinding(user_id=uuid4(), binding_state=other_state)]

    w.mock.scalars.side_effect = duplicates
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard()
    assert len(w.statements) == 3  # No epoch/session access after ambiguity.
    statement = w.statements[-1]
    assert statement._limit_clause.value == 2
    assert str(statement._order_by_clauses[0]).endswith("user_id")


def test_unique_binding_for_another_actor_refused() -> None:
    w = World()
    w.link.user_id = uuid4()
    with pytest.raises(CustomerAuthorityUnavailableError):
        w.guard()


def test_customer_guard_delegates_exact_external_recovery_permit() -> None:
    from datetime import UTC, datetime, timedelta

    from sbam_api.identity.session_transactions import RecoveryPermit

    w = World()
    guard = w.guard()
    permit = RecoveryPermit(
        w.context, "deployment", 1, datetime(2026, 12, 4, tzinfo=UTC) + timedelta(seconds=30)
    )
    guard.assert_recovery(cast(Session, w.mock), w.context, permit)
    w.central.assert_recovery.assert_called_once_with(permit)


@pytest.mark.parametrize(
    "changes",
    [
        {"user_id": uuid4()},
        {"tenant_id": uuid4()},
        {"keycloak_sub": "other"},
        {"session_id": "other"},
        {"client_id": "other"},
        {"roles": frozenset({SessionRole.ADMIN.value})},
    ],
)
def test_verified_user_cannot_be_swapped_after_authority_guard(changes: dict[str, Any]) -> None:
    from dataclasses import replace

    from sbam_api.core.auth import CurrentUser

    w = World()
    guard = w.guard()
    user = CurrentUser(
        UUID(w.context.actor_id),
        w.binding.subject,
        UUID(w.context.tenant_id),
        w.roles,
        session_id=w.binding.keycloak_sid,
        client_id=w.binding.client_id,
    )
    assert guard.assert_login_user(cast(Session, w.mock), w.context, user) == SessionRole.FDE
    with pytest.raises(CustomerAuthorityUnavailableError, match="verified login"):
        guard.assert_login_user(cast(Session, w.mock), w.context, replace(user, **changes))
