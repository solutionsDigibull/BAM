"""Client of the reviewed platform SQL routines (`db/platform_sql.py`), one dedicated LOGIN.

The platform-job LOGIN holds EXECUTE on exactly three routines and nothing else (no table access, no
BYPASSRLS itself); it is NOT a tenant principal and has no tenant mapping. Its endpoint and secret
come from trusted startup configuration (a 0600 JSON file plus a 0600 secret file), never from a
request. Every method is bounded and fails closed with one redacted error.
"""

import json
import uuid
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from sqlalchemy import URL, Engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from sbam_api.db.platform_sql import MAX_EVENTS, MAX_IDS
from sbam_api.db.session import WORKER_TIMEOUTS, make_engine


class PlatformUnavailableError(RuntimeError):
    """The platform interface could not be used; no detail (it could carry endpoint contents)."""


class _PlatformClient:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @classmethod
    def from_config(cls, path: Path) -> Self:
        try:
            if path.stat().st_mode & 0o077:
                raise PlatformUnavailableError("platform configuration permissions unsafe")
            data: dict[str, Any] = json.loads(path.read_text())
            secret = Path(str(data["secret_file"]))
            if secret.stat().st_mode & 0o077:
                raise PlatformUnavailableError("platform credential permissions unsafe")
            url = URL.create(
                "postgresql+psycopg",
                username=str(data["login"]),
                password=secret.read_text().strip(),
                host=str(data["host"]),
                port=int(data["port"]),
                database=str(data["database"]),
                query={"sslmode": str(data.get("sslmode", "verify-full"))},
            )
        except PlatformUnavailableError:
            raise
        except (OSError, ValueError, KeyError, TypeError):
            raise PlatformUnavailableError("platform configuration unavailable") from None
        engine = make_engine(
            url.render_as_string(hide_password=False),
            timeouts=WORKER_TIMEOUTS,
            poolclass=QueuePool,
            pool_size=1,
            max_overflow=1,
        )
        return cls(engine)

    def _call(self, sql: str, params: dict[str, Any]) -> list[Any]:
        try:
            with self._engine.begin() as conn:
                return list(conn.execute(text(sql), params).all())
        except Exception:
            raise PlatformUnavailableError("platform interface unavailable") from None

    def close(self) -> None:
        self._engine.dispose()


class PlatformOperator(_PlatformClient):
    """The operator-authority LOGIN (ADR 0049): EXECUTE on the `bam_platform.operator_*` routines
    only, no table access, not a tenant principal. The session gate admits/revokes a NULL-tenant
    super-admin session through it, never through a tenant-routed login (routing.py refuses a
    tenant-less request).
    """

    def sessions(self) -> sessionmaker[Session]:
        return sessionmaker(bind=self._engine, expire_on_commit=False)


class PlatformInvitations(_PlatformClient):
    """The invitation-accept LOGIN: EXECUTE on `accept_invitation_v1` only (no tenant principal)."""

    def accept(self, token_hash: str, now: datetime) -> dict[str, Any] | None:
        """The accepted invitation (id, tenant, roles) or None for every other case."""
        rows = self._call(
            "SELECT * FROM bam_platform.accept_invitation_v1(:h, CAST(:n AS timestamptz))",
            {"h": token_hash, "n": now},
        )
        if not rows:
            return None
        return {"id": rows[0][0], "tenant_id": rows[0][1], "roles": list(rows[0][2] or [])}


class PlatformWorkspaces(_PlatformClient):
    """The workspace-resolution LOGIN: EXECUTE on `workspaces_for_subject_v1` only."""

    MAX_WORKSPACES = 50

    def workspaces_for_subject(self, subject: str) -> list[dict[str, Any]]:
        """At most MAX_WORKSPACES. More is REFUSED, never a silently truncated list that would hide
        memberships: the routine returns one extra row exactly to show the overflow."""
        rows = self._call(
            "SELECT * FROM bam_platform.workspaces_for_subject_v1(:s)", {"s": subject}
        )
        if len(rows) > self.MAX_WORKSPACES:
            raise PlatformUnavailableError("too many workspaces")
        return [
            {
                "tenant_id": r[0],
                "tenant_name": r[1],
                "user_id": r[2],
                "portal_roles": list(r[3] or []),
                "status": r[4],
            }
            for r in rows
        ]


class PlatformAccounts(PlatformOperator):
    """The ACCOUNT session authority on the workspace-resolution LOGIN (the same trusted config):
    EXECUTE on the `bam_platform.account_*` routines. `sessions()` is the platform channel the
    session gate admits a no-tenant account through (`bam_platform.account_admit_v1`)."""


class PlatformJobs(_PlatformClient):
    def stale_temporal_runs(
        self, cutoff: datetime, limit: int = 100
    ) -> list[tuple[uuid.UUID, uuid.UUID, str, str, str | None]]:
        """RUNNING run-mirror rows of every tenant started before `cutoff`, oldest first (E1.7
        reconciler): a cross-tenant listing by design, so it goes through the reviewed routine
        rather than the per-tenant JOB sessions the write side of the same reconcile pass uses."""
        rows = self._call(
            "SELECT * FROM bam_platform.stale_temporal_runs_v1(CAST(:c AS timestamptz),:l)",
            {"c": cutoff, "l": limit},
        )
        return [(r[0], r[1], r[2], r[3], r[4]) for r in rows]

    def known_upload_ids(self, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        """Which of these upload ids have a reservation in ANY tenant (orphan discovery)."""
        wanted = sorted(set(ids), key=str)
        found: set[uuid.UUID] = set()
        for start in range(0, len(wanted), MAX_IDS):
            rows = self._call(
                "SELECT * FROM bam_platform.known_upload_ids_v1(:ids)",
                {"ids": wanted[start : start + MAX_IDS]},
            )
            found |= {row[0] for row in rows}
        return found

    def expire_invitations(self, now: datetime, limit: int = 5000) -> int:
        """PENDING invitations past expiry become EXPIRED in every tenant (audited per row)."""
        total = 0
        while True:
            rows = self._call(
                "SELECT bam_platform.expire_invitations_v1(CAST(:n AS timestamptz),:l)",
                {"n": now, "l": limit},
            )
            done = int(rows[0][0]) if rows else 0
            total += done
            if done < limit:
                return total

    def purge_email_outbox(
        self, now: datetime, delivered_days: int, failed_days: int, limit: int = 5000
    ) -> int:
        """Hard-delete delivered and terminally failed outbox rows past retention, in every tenant.
        Never a held, pending, sending or retrying row; evidence is one count-only audit row per
        tenant and state written by the routine."""
        total = 0
        while True:
            rows = self._call(
                "SELECT * FROM bam_platform.purge_email_outbox_v1("
                "CAST(:n AS timestamptz),:d,:f,:l)",
                {"n": now, "d": delivered_days, "f": failed_days, "l": limit},
            )
            done = sum(int(r[2]) for r in rows)
            total += done
            if done < limit:
                return total

    def purge_account_approvals(self, now: datetime, retain_days: int, limit: int = 5000) -> int:
        """Hard-delete unconsumed (PENDING/EXPIRED/LOCKED) approval intents past retention, in every
        tenant. Never a consumed approval; the evidence is one count-only audit row per tenant."""
        total = 0
        while True:
            rows = self._call(
                "SELECT * FROM bam_platform.purge_account_approvals_v1("
                "CAST(:n AS timestamptz),:d,:l)",
                {"n": now, "d": retain_days, "l": limit},
            )
            done = sum(int(r[1]) for r in rows)
            total += done
            if done < limit:
                return total

    def last_audit_written(self, entity: str) -> datetime | None:
        rows = self._call("SELECT bam_platform.last_audit_written_v1(:e)", {"e": entity})
        value: datetime | None = rows[0][0] if rows else None
        return value

    def import_audit_events(
        self, entity: str, rows: list[dict[str, Any]], summary: dict[str, Any] | None = None
    ) -> list[str]:
        """Append events once each; returns the event ids that were NEW (the rest existed)."""
        written: list[str] = []
        for start in range(0, max(len(rows), 1), MAX_EVENTS):
            chunk = rows[start : start + MAX_EVENTS]
            last = start + MAX_EVENTS >= len(rows)
            result = self._call(
                "SELECT * FROM bam_platform.import_audit_events_v1("
                "CAST(:e AS text),CAST(:r AS jsonb),CAST(:s AS jsonb))",
                {
                    "e": entity,
                    "r": json.dumps(chunk),
                    "s": json.dumps(summary) if (summary and last) else None,
                },
            )
            written += [row[0] for row in result]
        return written


def accept_membership(
    client: "PlatformAccounts",
    *,
    issuer: str,
    subject: str,
    sid: str,
    token_hash: str,
    verified_email: str | None,
    email_verified: bool,
    display_name: str | None,
) -> dict[str, Any] | None:
    """Accept a membership invitation as the signed-in account.

    Calls `bam_platform.accept_membership_v1`. The address bound to the invitation is the
    account's VERIFIED email only: an unverified or missing email is refused here, before any
    database call, and the argument has no request-body source. The routine re-checks the
    account session. None for every refusal (the API answers one 404)."""
    if not email_verified or not verified_email:
        return None
    rows = client._call(
        "SELECT * FROM bam_platform.accept_membership_v1(:i,:s,:sid,:h,:e,:n)",
        {
            "i": issuer,
            "s": subject,
            "sid": sid,
            "h": token_hash,
            "e": verified_email.lower(),
            "n": display_name,
        },
    )
    if not rows:
        return None
    r = rows[0]
    return {
        "invitation_id": r[0],
        "tenant_id": r[1],
        "tenant_name": r[2],
        "roles": list(r[3] or []),
        "user_id": r[4],
    }
