# ruff: noqa: E501
"""Raw SQL of the provisioning executor's JOB path (the only place it is allowed): the two reviewed routines and
the tenant advisory lock. No other statement; no table DML here (the JOB principal has none on `users`).
"""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import text  # noqa: TID251 - the two reviewed routine calls and the advisory lock
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

SessionFactory = Callable[[], Session]  # a sessionmaker, or one tenant's JOB session checkout


class RoutineMirror:
    """The JOB principal's way to change the membership mirror (routing ON): the reviewed routines
    `bam_auth.apply_provisioning_authorize_v1` / `apply_provisioning_mirror_v1` (db/auth_provisioning_sql.py).
    The JOB has no DML on `users`; the routines derive tenant, email and roles from the operation and the held
    lease, and refuse (SQLSTATE SBAUT) anything else. A refusal is a lost lease or fault, never "revoked": that
    is the routine's explicit 'REVOKED' answer."""

    def authorize(self, session: Session, operation_id: UUID, owner: UUID, fence: int) -> bool:
        try:
            answer = session.execute(
                text("SELECT bam_auth.apply_provisioning_authorize_v1(:o, :w, :f)"),
                {"o": operation_id, "w": owner, "f": fence},
            ).scalar_one()
        except DBAPIError as exc:
            raise LeaseFaultError from exc
        return bool(answer == "OK")

    def apply(
        self,
        session: Session,
        operation_id: UUID,
        action: str,
        subject: str,
        owner: UUID,
        fence: int,
    ) -> str:
        try:
            return str(
                session.execute(
                    text("SELECT bam_auth.apply_provisioning_mirror_v1(:o, :a, :s, :w, :f)"),
                    {"o": operation_id, "a": action, "s": subject, "w": owner, "f": fence},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise LeaseFaultError from exc


class LeaseFaultError(Exception):
    """The routine refused: the lease, fence or operation is not the caller's (or the mirror is not ours)."""


def advisory_tenant_lock(session: Session, tenant_id: UUID) -> None:
    """Serialize the executors of one tenant for this transaction. The JOB principal holds no UPDATE on
    `tenants`, so it cannot take the row lock the admin paths use; the lock key is the routines' own.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"bam_auth:tenant:{tenant_id}"},
    )
