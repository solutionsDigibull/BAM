"""Enroll or retire a terminal-settlement verifier authority (migration 0096's own
`financial_verifier_enrollments`): the internal path, run by an operator with the OWNER database
role (`DATABASE_URL`), never by the API or by `bam_finance.settle_v1` itself — same pattern as
`super_admin.admin`.

    python -m sbam_api.financial_reservations.terminal_admin enroll <account-uuid> \
        --authority <uuid> --key-version <text> --by <operator> [--evidence sha256:<hex>]
    python -m sbam_api.financial_reservations.terminal_admin retire <account-uuid> \
        --authority <uuid> --generation <int> --by <operator>

Deliberately never called from `settle_v1` (reviewer direction, 2026-12-15): an automated path
that provisions its own verifier identity and then satisfies it is circular, even though
`guard_terminal_evidence`'s live trigger keeps the DATA honest either way. Enrollment is real,
operator-driven provisioning, kept outside the hot path — same posture as the Keycloak-erasure
credential and `super_admin.admin`'s own CLI-only grant.

The enrollment row and its `audit_log` row (action `FINANCE_VERIFIER_ENROLLED` /
`FINANCE_VERIFIER_RETIRED`) are written in ONE transaction: `guard_terminal_evidence` (0096,
already live) refuses an enrollment insert/update that isn't backed by an exact, matching audit
row, so there is no path to an unaudited enrollment.
"""

import argparse
import uuid
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy.orm import Session

from sbam_api.audit.models import AuditLog
from sbam_api.core.ids import uuid7
from sbam_api.core.logging import configure_logging
from sbam_api.core.settings import load_settings
from sbam_api.db.base import utcnow
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.financial_reservations.terminal_models import FinancialVerifierEnrollment

ENROLLED = "FINANCE_VERIFIER_ENROLLED"
RETIRED = "FINANCE_VERIFIER_RETIRED"
ENTITY = "financial_verifier_enrollments"


def _entity_id(authority_id: uuid.UUID, generation: int) -> str:
    return f"{authority_id}:{generation}"


def enroll(
    session: Session,
    account_id: uuid.UUID,
    authority_id: uuid.UUID,
    *,
    key_version: str,
    by: str,
    evidence_sha256: str,
    valid_years: int = 10,
) -> int:
    """Create generation 1 for a fresh `authority_id`, or the next generation for one already
    bound to this SAME account (0096's own guard refuses binding one authority_id to two
    different accounts, ever). Returns the generation written."""
    last = (
        session.query(FinancialVerifierEnrollment.generation)
        .filter(FinancialVerifierEnrollment.authority_id == authority_id)
        .order_by(FinancialVerifierEnrollment.generation.desc())
        .first()
    )
    generation = (last[0] + 1) if last else 1
    now = utcnow()
    audit_id = uuid7()
    session.add(
        AuditLog(
            id=audit_id,
            tenant_id=None,
            actor_id=by,
            action=ENROLLED,
            entity_type=ENTITY,
            entity_id=_entity_id(authority_id, generation),
            correlation_id=str(uuid.uuid4()),
            at=now,
        )
    )
    session.add(
        FinancialVerifierEnrollment(
            authority_id=authority_id,
            generation=generation,
            financial_account_id=account_id,
            verifier_kind="system-settlement",
            key_version=key_version,
            can_bound=False,
            can_terminal=True,
            valid_from=now,
            valid_until=now + timedelta(days=365 * valid_years),
            evidence_sha256=evidence_sha256,
            audit_id=audit_id,
            retired_at=None,
            retirement_audit_id=None,
        )
    )
    session.commit()
    return generation


def retire(session: Session, authority_id: uuid.UUID, generation: int, *, by: str) -> bool:
    """Retire one enrollment generation. False (no change) if it has no row or is already
    retired."""
    row = (
        session.query(FinancialVerifierEnrollment)
        .filter(
            FinancialVerifierEnrollment.authority_id == authority_id,
            FinancialVerifierEnrollment.generation == generation,
        )
        .one_or_none()
    )
    if row is None or row.retired_at is not None:
        return False
    now = utcnow()
    audit_id = uuid7()
    session.add(
        AuditLog(
            id=audit_id,
            tenant_id=None,
            actor_id=by,
            action=RETIRED,
            entity_type=ENTITY,
            entity_id=_entity_id(authority_id, generation),
            correlation_id=str(uuid.uuid4()),
            at=now,
        )
    )
    row.retired_at = now
    row.retirement_audit_id = audit_id
    session.commit()
    return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m sbam_api.financial_reservations.terminal_admin"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("enroll")
    p.add_argument("account_id", type=uuid.UUID)
    p.add_argument("--authority", required=True, type=uuid.UUID)
    p.add_argument("--key-version", required=True)
    p.add_argument("--by", required=True, help="who is doing this (recorded in the audit log)")
    p.add_argument("--evidence", default="sha256:" + "0" * 64)
    p.add_argument("--valid-years", type=int, default=10)

    p = sub.add_parser("retire")
    p.add_argument("account_id", type=uuid.UUID)
    p.add_argument("--authority", required=True, type=uuid.UUID)
    p.add_argument("--generation", required=True, type=int)
    p.add_argument("--by", required=True)

    args = parser.parse_args(argv)
    configure_logging()
    settings = load_settings()
    sessions = make_sessionmaker(make_engine(settings.database_url))
    with sessions() as session:
        if args.command == "enroll":
            generation = enroll(
                session,
                args.account_id,
                args.authority,
                key_version=args.key_version,
                by=args.by,
                evidence_sha256=args.evidence,
                valid_years=args.valid_years,
            )
            print(f"enrolled: authority={args.authority} generation={generation}")
        else:
            changed = retire(session, args.authority, args.generation, by=args.by)
            print("retired" if changed else "no such active enrollment: no change")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
