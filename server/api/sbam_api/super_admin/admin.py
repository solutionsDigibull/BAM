"""Grant and revoke a super-admin (ADR 0049): the internal path, run by an operator with the
OWNER database role (`DATABASE_URL`), never by the API (its role `sbam_app` cannot write the table).

    python -m sbam_api.super_admin.admin grant  <keycloak-sub> --by <operator> [--note TEXT]
    python -m sbam_api.super_admin.admin revoke <keycloak-sub> --by <operator>

The row and its `audit_log` row are written in ONE transaction: a grant or a revoke is never
unaudited. Granting twice, or revoking a subject with no row, changes nothing and writes no
audit row.
"""

import argparse
import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.logging import configure_logging
from sbam_api.core.settings import load_settings
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.super_admin import repository

GRANTED = "SUPER_ADMIN_GRANTED"
REVOKED = "SUPER_ADMIN_REVOKED"
ENTITY = "super_admin_grant"


def _audit(session: Session, *, by: str, action: str, sub: str, note: str | None = None) -> None:
    record(
        session,
        tenant_id=None,  # platform event: a super-admin has no tenant
        actor_id=by,
        action=action,
        entity_type=ENTITY,
        entity_id=sub,
        correlation_id=str(uuid.uuid4()),
        after={"note": note} if note else None,
    )


def grant(session: Session, sub: str, *, by: str, note: str | None = None) -> bool:
    """Add `sub` to the allow-list. False when it was already there (nothing written)."""
    if repository.is_granted(session, sub):
        return False
    repository.add_grant(session, sub, by, note)
    _audit(session, by=by, action=GRANTED, sub=sub, note=note)
    session.commit()
    return True


def revoke(session: Session, sub: str, *, by: str) -> bool:
    """Remove `sub`. False when it had no row (nothing written). Effective on the next request."""
    if not repository.delete_grant(session, sub):
        session.rollback()
        return False
    _audit(session, by=by, action=REVOKED, sub=sub)
    session.commit()
    return True


def _valid_sub(value: str) -> str:
    try:
        return str(uuid.UUID(value))  # Keycloak subjects are UUIDs
    except ValueError:
        raise argparse.ArgumentTypeError("the Keycloak subject must be a UUID") from None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sbam_api.super_admin.admin")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("grant", "revoke"):
        p = sub.add_parser(name)
        p.add_argument("keycloak_sub", type=_valid_sub)
        p.add_argument("--by", required=True, help="who is doing this (recorded in the audit log)")
        if name == "grant":
            p.add_argument("--note", default=None)
    args = parser.parse_args(argv)

    configure_logging()
    settings = load_settings()
    sessions = make_sessionmaker(make_engine(settings.database_url))
    with sessions() as session:
        if args.command == "grant":
            changed = grant(session, args.keycloak_sub, by=args.by, note=args.note)
            print("granted" if changed else "already granted: no change")
        else:
            changed = revoke(session, args.keycloak_sub, by=args.by)
            print("revoked" if changed else "no such grant: no change")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
