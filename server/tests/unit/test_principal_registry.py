"""Maintenance command input/refusal behavior without database services."""

import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from sbam_api.tenancy.principal_registry import register_principal, retire_principal
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalBinding

BINDING = PrincipalBinding(uuid.UUID(int=1), "tenant_a", "shared", 1)


def test_registry_t01_existing_schema_is_refused_without_ddl() -> None:
    connection = MagicMock()
    connection.exec_driver_sql.return_value.first.side_effect = [(False,) * 7, (1,)]
    with pytest.raises(ValueError, match="existing"):
        install_registry(connection)
    assert connection.exec_driver_sql.call_count == 3


@pytest.mark.parametrize("owner", [None, (True,) + (False,) * 6, (False,) * 6 + (True,)])
def test_registry_t02_missing_login_or_member_owner_refuses(owner: object) -> None:
    connection = MagicMock()
    connection.exec_driver_sql.return_value.first.return_value = owner
    with pytest.raises(ValueError, match="NOLOGIN"):
        install_registry(connection)
    assert connection.exec_driver_sql.call_count == 2


@pytest.mark.parametrize("oid", [0, -1, 2**32, True])
def test_registry_t03_bad_role_oid_does_not_reach_sql(oid: int) -> None:
    connection = MagicMock()
    with pytest.raises(ValueError, match="OID"):
        retire_principal(connection, role_oid=oid, operation_id=uuid.UUID(int=2))
    connection.exec_driver_sql.assert_not_called()


def test_registry_t04_registration_refuses_wrong_database() -> None:
    connection = MagicMock()
    connection.exec_driver_sql.return_value.scalar_one.return_value = "other"
    with pytest.raises(ValueError, match="database"):
        register_principal(
            connection,
            BINDING,
            role_oid=123,
            valid_until=datetime.now(UTC),
            operation_id=uuid.UUID(int=2),
        )
    assert connection.exec_driver_sql.call_count == 1


def test_registry_t05_registration_refuses_naive_expiry() -> None:
    connection = MagicMock()
    with pytest.raises(ValueError, match="aware"):
        register_principal(
            connection,
            BINDING,
            role_oid=123,
            valid_until=datetime(2026, 12, 4),
            operation_id=uuid.UUID(int=2),
        )
    connection.exec_driver_sql.assert_not_called()
