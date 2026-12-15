"""Static/unit proof of the routing wiring and the reviewed exposure policy (no database)."""

import json
import os
import uuid
from pathlib import Path

import pytest
from sbam_api.core.request_session import RequestSession, current_route
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.tenancy.exposure_specs import (
    APPEND_ONLY,
    AUDIT_APPEND,
    HARD_DELETE,
    all_exposures,
    exposure_for,
)
from sbam_api.tenancy.policy_catalog import CATALOG, Classification
from sbam_api.tenancy.principal_pools import PoolConfig, PrincipalPoolManager, StaticDirectory
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalPurpose,
    PrincipalUnavailableError,
)
from sbam_api.tenancy.runtime import FileRoutingConfig
from sqlalchemy.orm import sessionmaker

T = uuid.UUID(int=7)


def test_exposure_covers_every_catalogued_table_and_never_grants_dangerous_privileges() -> None:
    specs = all_exposures()
    assert set(specs) == set(CATALOG)
    allowed = {"SELECT", "INSERT", "UPDATE", "DELETE"}
    for name, spec in specs.items():
        for purpose, privileges in spec.privileges.items():
            assert set(privileges) <= allowed, (name, purpose)
            assert "DELETE" not in privileges or name in HARD_DELETE, name
            if name in APPEND_ONLY:
                assert not {"UPDATE", "DELETE"} & set(privileges), name


def test_exposure_platform_authority_and_finance_have_no_tenant_access() -> None:
    for name, policy in CATALOG.items():
        if (
            policy.classification is Classification.SECURITY_AUTHORITY
            and policy.tenant_locator is None
        ):
            assert exposure_for(name).privileges == {}, name
    for name in (
        "expense_events",
        "usage_observations",
        "financial_accounts",
        "metering_producers",
    ):
        assert exposure_for(name).privileges == {}, name
    assert exposure_for("global_principals").privileges == {}


def test_exposure_private_stores_only_for_the_private_purpose() -> None:
    for name in ("notifications", "assistant_threads", "project_connections"):
        spec = exposure_for(name)
        assert set(spec.privileges) == {PrincipalPurpose.PRIVATE}, name
    for purpose in (PrincipalPurpose.READ, PrincipalPurpose.COMMAND, PrincipalPurpose.JOB):
        assert not exposure_for("notifications").for_purpose(purpose)


def test_exposure_read_purpose_never_writes_and_jobs_never_write_authority() -> None:
    for name, spec in all_exposures().items():
        allowed = {"SELECT", "INSERT"} if name in AUDIT_APPEND else {"SELECT"}
        assert set(spec.for_purpose(PrincipalPurpose.READ)) <= allowed, name
    assert not exposure_for("project_members").for_purpose(PrincipalPurpose.JOB)
    # Invariant: a JOB never writes a SESSION/CREDENTIAL authority table (leases, sessions, grants,
    # users). The provisioning QUEUE is the single reviewed exception (ADR 0050): the executor
    # reads accepted invitations (SELECT only) and owns its operation journal by NAMED columns.
    # `users` changes only through the reviewed routine `bam_auth.apply_provisioning_mirror_v1`,
    # never a JOB grant beyond the sync relay's.
    from sbam_api.tenancy.exposure_specs import JOB_EXTRA_COLUMNS, TENANT_AUTHORITY

    assert exposure_for("invitations").for_purpose(PrincipalPurpose.JOB) == ("SELECT",)
    assert set(JOB_EXTRA_COLUMNS) == {"identity_provisioning_operations", "invitations"}
    assert JOB_EXTRA_COLUMNS["invitations"] == ()
    assert [p for p, _ in JOB_EXTRA_COLUMNS["identity_provisioning_operations"]] == [
        "INSERT",
        "UPDATE",
    ]
    for name in TENANT_AUTHORITY:
        assert set(exposure_for(name).for_purpose(PrincipalPurpose.JOB)) <= {"SELECT"}, name
    # users: SELECT only at table level; the sync relay's UPDATE is two named columns (JOB_COLUMNS).
    assert exposure_for("users").for_purpose(PrincipalPurpose.JOB) == ("SELECT",)
    from sbam_api.tenancy.exposure_specs import JOB_COLUMNS

    assert JOB_COLUMNS["users"] == (
        "UPDATE",
        ("idp_sync_pending_at", "idp_synced_roles", "updated_at"),
    )


def test_private_may_only_mark_notification_intents_delivered() -> None:
    """C4a: the PRIVATE relay's whole new grant is UPDATE of three delivery-state columns of
    `notification_outbox`; never the intent's type, payload, audit id, tenant or creation time."""
    from sbam_api.tenancy.exposure_specs import PRIVATE_EXTRA_COLUMNS

    assert set(PRIVATE_EXTRA_COLUMNS) == {"notification_outbox"}
    assert PRIVATE_EXTRA_COLUMNS["notification_outbox"] == (
        ("UPDATE", ("dispatched_at", "attempts", "last_error")),
    )
    assert exposure_for("notification_outbox").for_purpose(PrincipalPurpose.PRIVATE) == ("SELECT",)


def _config(tmp_path: Path, mode: int = 0o600) -> Path:
    secrets = tmp_path / "s"
    secrets.mkdir(mode=0o700)
    (secrets / "login_a").write_text("pw")
    os.chmod(secrets / "login_a", 0o600)
    path = tmp_path / "routing.json"
    path.write_text(
        json.dumps(
            {
                "host": "db.example.test",
                "port": 5432,
                "secrets_dir": str(secrets),
                "bindings": [
                    {
                        "tenant_id": str(T),
                        "login": "login_a",
                        "database": "bam",
                        "generation": 1,
                        "purpose": "read",
                    }
                ],
            }
        )
    )
    os.chmod(path, mode)
    return path


def test_runtime_config_issues_scoped_credential_and_refuses_unknown_binding(
    tmp_path: Path,
) -> None:
    config = FileRoutingConfig(_config(tmp_path))
    (binding,) = config.bindings()
    capability = config.capability(binding)
    assert capability.url.username == "login_a"
    assert capability.url.password == "pw"  # noqa: S105
    other = PrincipalBinding(T, "login_b", "bam", 1, PrincipalPurpose.READ)
    with pytest.raises(PrincipalUnavailableError):
        config.capability(other)
    assert "pw" not in repr(capability)  # secrets stay out of reprs/logs


def test_runtime_config_fails_closed_on_unsafe_permissions_and_corruption(tmp_path: Path) -> None:
    unsafe = FileRoutingConfig(_config(tmp_path, 0o644))
    with pytest.raises(PrincipalUnavailableError):
        unsafe.bindings()
    path = tmp_path / "bad.json"
    path.write_text("{not json")
    os.chmod(path, 0o600)
    with pytest.raises(PrincipalUnavailableError):
        FileRoutingConfig(path).bindings()
    with pytest.raises(PrincipalUnavailableError):
        FileRoutingConfig(tmp_path / "missing.json").bindings()


def test_routed_sessions_on_has_no_legacy_factory_and_tenantless_requests_fail_closed() -> None:
    manager = PrincipalPoolManager(
        directory=StaticDirectory(lambda: frozenset()),
        issue=lambda b: (_ for _ in ()).throw(PrincipalUnavailableError("x")),
        config=PoolConfig(),
    )
    with pytest.raises(ValueError):
        RoutedSessions(manager, mode=RoutingMode.ON, legacy=sessionmaker())
    with pytest.raises(ValueError):
        RoutedSessions(manager, mode=RoutingMode.SHADOW)
    with pytest.raises(ValueError):
        RoutedSessions(manager, mode=RoutingMode.OFF)
    routed = RoutedSessions(manager, mode=RoutingMode.ON)
    with pytest.raises(PrincipalUnavailableError):
        routed()  # outside a request there is no verified tenant: no session, no fallback
    with pytest.raises(PrincipalUnavailableError):
        routed.for_tenant(T, PrincipalPurpose.READ)  # directory has no binding: closed


def test_request_purpose_only_rises_and_default_outside_request_is_command() -> None:
    assert current_route() == (None, PrincipalPurpose.COMMAND)
    holder = RequestSession()
    levels = [holder.purpose]
    holder.require_purpose(PrincipalPurpose.COMMAND)
    levels.append(holder.purpose)
    holder.require_purpose(PrincipalPurpose.READ)  # never lowered
    levels.append(holder.purpose)
    assert levels == [PrincipalPurpose.READ, PrincipalPurpose.COMMAND, PrincipalPurpose.COMMAND]
