# ruff: noqa: E501
"""Python port of the central authority SQL core (`db/auth_write_sql.py`): the ONLY way the API touches
authority state. Every call is one statement on the caller's own tenant principal; the database
derives the tenant from the login, so nothing here can name another tenant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from sbam_api.db.auth_write_sql import SQLSTATE


@dataclass(frozen=True)
class Admission:
    outcome: str  # "ALLOW" | "DENY"
    reason: str | None
    expires_at: datetime | None
    idle_expires_at: datetime | None


def refused(exc: DBAPIError) -> bool:
    """True when the database refused with the authority diagnostic (SBAUT)."""
    return getattr(exc.orig, "sqlstate", None) == SQLSTATE


def admit(
    session: Any,
    *,
    issuer: str,
    subject: str,
    sid: str,
    client: str,
    user_id: object,
    auth_time: datetime,
    idle_seconds: int,
    absolute_seconds: int,
    human: bool,
) -> Admission:
    row = session.execute(
        text(
            "SELECT outcome,reason,expires_at,idle_expires_at FROM bam_auth.admit_session_v1("
            ":i,:s,:sid,:c,:u,:a,:idle,:abs,:h)"
        ),
        {
            "i": issuer,
            "s": subject,
            "sid": sid,
            "c": client,
            "u": user_id,
            "a": auth_time,
            "idle": idle_seconds,
            "abs": absolute_seconds,
            "h": human,
        },
    ).one()
    return Admission(row[0], row[1], row[2], row[3])


def revoke_session(session: Any, *, issuer: str, sid: str) -> bool:
    return bool(
        session.execute(
            text("SELECT bam_auth.revoke_session_v1(:i,:sid)"), {"i": issuer, "sid": sid}
        ).scalar_one()
    )


def revoke_all(session: Any, *, issuer: str, subject: str, sid: str) -> int:
    return int(
        session.execute(
            text("SELECT bam_auth.revoke_all_v1(:i,:s,:sid)"),
            {"i": issuer, "s": subject, "sid": sid},
        ).scalar_one()
    )


def operator_admit(
    session: Any,
    *,
    issuer: str,
    subject: str,
    sid: str,
    auth_time: datetime,
    idle_seconds: int,
    absolute_seconds: int,
    human: bool,
) -> Admission:
    """Platform-operator session admission (`bam_platform.operator_admit_v1`). Operators have no
    tenant; this runs on the platform channel, not a tenant-routed login. Enforces the active grant,
    principal epoch, family generation and idle/absolute expiry exactly like a tenant admission."""
    row = session.execute(
        text(
            "SELECT outcome,reason,expires_at,idle_expires_at FROM bam_platform.operator_admit_v1("
            ":i,:s,:sid,:a,:idle,:abs,:h)"
        ),
        {
            "i": issuer,
            "s": subject,
            "sid": sid,
            "a": auth_time,
            "idle": idle_seconds,
            "abs": absolute_seconds,
            "h": human,
        },
    ).one()
    return Admission(row[0], row[1], row[2], row[3])


def filetype_import(
    session: Any,
    *,
    issuer: str,
    subject: str,
    sid: str,
    key: str,
    sha256: str,
    label: str | None,
    rows: list[dict[str, Any]],
    before: dict[str, Any],
    warnings: list[str],
) -> int:
    """`bam_platform.filetype_import_v1`: the platform admin-write (operator authority re-verified inside, the
    rows + one audit + one journal row in one transaction, idempotent on `key`). Returns the rows written.
    """
    import json

    return int(
        session.execute(
            text(
                "SELECT bam_platform.filetype_import_v1(:i,:s,:sid,:k,:sha,:lbl,CAST(:rows AS jsonb),"
                "CAST(:before AS jsonb),CAST(:warn AS jsonb))"
            ),
            {
                "i": issuer,
                "s": subject,
                "sid": sid,
                "k": key,
                "sha": sha256,
                "lbl": label,
                "rows": json.dumps(rows),
                "before": json.dumps(before),
                "warn": json.dumps(warnings),
            },
        ).scalar_one()
    )


def filetype_current(
    session: Any, *, issuer: str, subject: str, sid: str
) -> dict[str, dict[str, Any]]:
    """`bam_platform.filetype_current_v1`: the newest payload of every Filetype row that has a stored version
    (operator authority re-verified inside SQL). Row label -> payload."""
    rows = session.execute(
        text("SELECT row_label, payload FROM bam_platform.filetype_current_v1(:i,:s,:sid)"),
        {"i": issuer, "s": subject, "sid": sid},
    ).all()
    return {str(r.row_label): dict(r.payload) for r in rows}


def filetype_quarantine(
    session: Any,
    *,
    issuer: str,
    subject: str,
    sid: str,
    sha256: str,
    signature: str,
    quarantine_key: str,
) -> None:
    """`bam_platform.filetype_quarantine_v1`: the platform audit row of an infected workbook."""
    session.execute(
        text("SELECT bam_platform.filetype_quarantine_v1(:i,:s,:sid,:sha,:sig,:k)"),
        {
            "i": issuer,
            "s": subject,
            "sid": sid,
            "sha": sha256,
            "sig": signature,
            "k": quarantine_key,
        },
    )


def smtp_health(
    session: Any, *, issuer: str, subject: str, sid: str
) -> tuple[bool, Any, str | None] | None:
    """`bam_platform.smtp_health_v1`: (ok, at, allowlisted error class) of the newest finished delivery, or None = unknown."""
    row = session.execute(
        text("SELECT ok, at, error_class FROM bam_platform.smtp_health_v1(:i,:s,:sid)"),
        {"i": issuer, "s": subject, "sid": sid},
    ).first()
    return None if row is None else (bool(row.ok), row.at, row.error_class)


def account_admit(
    session: Any,
    *,
    issuer: str,
    subject: str,
    sid: str,
    auth_time: datetime,
    idle_seconds: int,
    absolute_seconds: int,
    human: bool,
) -> Admission:
    """Account session admission (`bam_platform.account_admit_v1`): a verified account that has NOT selected a
    workspace. Platform channel (the workspace-resolution LOGIN), fail-closed like the operator path.
    """
    row = session.execute(
        text(
            "SELECT outcome,reason,expires_at,idle_expires_at FROM bam_platform.account_admit_v1("
            ":i,:s,:sid,:a,:idle,:abs,:h)"
        ),
        {
            "i": issuer,
            "s": subject,
            "sid": sid,
            "a": auth_time,
            "idle": idle_seconds,
            "abs": absolute_seconds,
            "h": human,
        },
    ).one()
    return Admission(row[0], row[1], row[2], row[3])


def account_revoke_session(session: Any, *, issuer: str, sid: str) -> bool:
    return bool(
        session.execute(
            text("SELECT bam_platform.account_revoke_session_v1(:i,:sid)"),
            {"i": issuer, "sid": sid},
        ).scalar_one()
    )


def account_revoke_all(session: Any, *, issuer: str, subject: str, sid: str) -> int:
    return int(
        session.execute(
            text("SELECT bam_platform.account_revoke_all_v1(:i,:s,:sid)"),
            {"i": issuer, "s": subject, "sid": sid},
        ).scalar_one()
    )


def operator_revoke_session(session: Any, *, issuer: str, sid: str) -> bool:
    return bool(
        session.execute(
            text("SELECT bam_platform.operator_revoke_session_v1(:i,:sid)"),
            {"i": issuer, "sid": sid},
        ).scalar_one()
    )


def retire_binding(session: Any, *, subject: str, reason: str) -> int:
    return int(
        session.execute(
            text("SELECT bam_auth.retire_binding_v1(:s,:r)"), {"s": subject, "r": reason[:64]}
        ).scalar_one()
    )


def hold_central(session: Any, *, issuer: str, subject: str, sid: str) -> None:
    session.execute(
        text("SELECT bam_auth.hold_central_v1(:i,:s,:sid)"),
        {"i": issuer, "s": subject, "sid": sid},
    )


def hold_lease(session: Any, *, issuer: str, subject: str, sid: str, user_id: object) -> None:
    session.execute(
        text("SELECT bam_auth.hold_lease_v1(:i,:s,:sid,:u)"),
        {"i": issuer, "s": subject, "sid": sid, "u": user_id},
    )


def admission_capture(session: Any, *, issuer: str, subject: str, sid: str, user_id: object) -> Any:
    """CURRENT admission capture (`bam_auth.admission_capture_v1`); takes R0/R1 FOR SHARE to COMMIT."""
    return session.execute(
        text(
            "SELECT issuer_id,principal_id,family_id,principal_epoch,family_generation,"
            "tenant_binding_revision,lease_id,client_id,grant_version "
            "FROM bam_auth.admission_capture_v1(:i,:s,:sid,:u)"
        ),
        {"i": issuer, "s": subject, "sid": sid, "u": user_id},
    ).one()


def apply_lease_mutation(
    session: Any,
    *,
    lease: object,
    admission: object,
    actor: object,
    expected: int,
    client: str,
    auth_generation: int,
    grant_epoch: int,
    deployment: str,
    recovery: int,
    last_interactive: datetime,
    observed: datetime,
    idle: int,
    absolute: int,
    token: int,
    step_up: int,
    revoked: bool,
    terminal: str | None,
    new_version: int,
    operation_id: str,
    fingerprint: str,
    context_key: str,
    outcome: str,
    reason: str,
    result_revision: int | None,
    result_expires: datetime | None,
    deny_until: datetime,
) -> None:
    """The ONLY lease+journal write (`bam_auth.apply_lease_mutation_v1`); raises DBAPIError (SBAUT)."""
    session.execute(
        text(
            "SELECT bam_auth.apply_lease_mutation_v1(:l,:adm,:act,:exp,:cl,:ag,:ge,:dep,:rec,:li,:obs,"
            ":idle,:abs,:tok,:step,:rev,:term,:nv,:op,:fp,:ck,:out,:why,:rr,:re,:du)"
        ),
        {
            "l": lease,
            "adm": admission,
            "act": actor,
            "exp": expected,
            "cl": client,
            "ag": auth_generation,
            "ge": grant_epoch,
            "dep": deployment,
            "rec": recovery,
            "li": last_interactive,
            "obs": observed,
            "idle": idle,
            "abs": absolute,
            "tok": token,
            "step": step_up,
            "rev": revoked,
            "term": terminal,
            "nv": new_version,
            "op": operation_id,
            "fp": fingerprint,
            "ck": context_key,
            "out": outcome,
            "why": reason,
            "rr": result_revision,
            "re": result_expires,
            "du": deny_until,
        },
    )


def bound_fingerprint(
    tenant: object, actor: object, lease: object, operation_id: str, base: str
) -> str:
    """What `apply_lease_mutation_v1` STORES as the journal fingerprint (see the routine)."""
    import hashlib

    return hashlib.sha256(f"{tenant}:{actor}:{lease}:{operation_id}:{base}".encode()).hexdigest()
