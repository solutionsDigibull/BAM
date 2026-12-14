"""Queries on `super_admin_grants`. The API only reads (`is_granted`): its role cannot write the
table. The writers are used by `super_admin.admin`, run with the owner database role."""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from sbam_api.super_admin.models import SuperAdminGrant


def is_granted(session: Session, keycloak_sub: str) -> bool:
    """True when `keycloak_sub` has a grant row. Read on every call: no cache (ADR 0049)."""
    return (
        session.scalar(
            select(SuperAdminGrant.id).where(SuperAdminGrant.keycloak_sub == keycloak_sub)
        )
        is not None
    )


def add_grant(session: Session, keycloak_sub: str, granted_by: str, note: str | None) -> None:
    session.add(SuperAdminGrant(keycloak_sub=keycloak_sub, granted_by=granted_by, note=note))


def delete_grant(session: Session, keycloak_sub: str) -> int:
    """Rows removed (0 or 1)."""
    result = session.execute(
        delete(SuperAdminGrant).where(SuperAdminGrant.keycloak_sub == keycloak_sub)
    )
    return int(result.rowcount)  # type: ignore[attr-defined]
