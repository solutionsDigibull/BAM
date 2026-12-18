"""Renew the per-tenant database principal bindings before they expire (release 20261218).

A binding in `bam_guard.principal_bindings` is valid until `valid_until`, and the guard forbids changing it. Renewal is
therefore a NEW credential generation per (tenant, purpose): `provision_principal` creates the next generation's LOGIN
and registers it, the routing config (hot-reloaded, the newest generation wins) gains it, then the old generation is
retired through `bam_guard.retire_principal`, its LOGIN disabled and its backends terminated. No row is updated
directly and no role is dropped.

Runs inside the sbam-api image (compose service `routing-init` mounts the routing volume):

    python /scripts/routing/renew_principals.py                      # --check (default): read-only, prints the plan
    python /scripts/routing/renew_principals.py --apply --backup-path /run/routing/backups/<dir>

`--check` exits 0 when nothing is due, 2 with an `ALERT` line when a binding is expired or due within
`--renew-before-days`; run it from a timer (scripts/ops/systemd/sbam-renew-principals.timer). `--apply` renews only
what is due, so it is idempotent. It refuses without an existing, non-empty `--backup-path`. Secrets are written 0600
into the routing volume and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Row:
    role_oid: int
    role_name: str
    tenant_id: str
    generation: int
    purpose: str
    state: str
    valid_until: datetime


@dataclass(frozen=True)
class Renewal:
    tenant_id: str
    purpose: str
    next_generation: int | None  # None: nothing to issue, only superseded older generations to retire
    retire: tuple[Row, ...]  # every still-ACTIVE older generation of this (tenant, purpose)
    reason: str


def plan_renewals(rows: list[Row], now: datetime, renew_before: timedelta) -> list[Renewal]:
    """What is due: a (tenant, purpose) whose newest ACTIVE binding is missing, expired or expires within the window.
    Pure function (no I/O) so the policy is unit-tested."""
    groups: dict[tuple[str, str], list[Row]] = {}
    for row in rows:
        groups.setdefault((row.tenant_id, row.purpose), []).append(row)
    plan: list[Renewal] = []
    for (tenant, purpose), members in sorted(groups.items()):
        active = sorted((r for r in members if r.state == "ACTIVE"), key=lambda r: r.generation)
        newest = active[-1] if active else None
        if newest is not None and newest.valid_until > now + renew_before:
            # nothing to issue; but an older ACTIVE generation left behind by an interrupted run is retired now
            stale = tuple(r for r in active if r.generation < newest.generation)
            if stale:
                plan.append(Renewal(tenant, purpose, None, stale, "older generation superseded, not yet retired"))
            continue
        if newest is None:
            reason = "no active binding"
        elif newest.valid_until <= now:
            reason = f"generation {newest.generation} expired {newest.valid_until.isoformat()}"
        else:
            reason = f"generation {newest.generation} expires {newest.valid_until.isoformat()}"
        plan.append(
            Renewal(tenant, purpose, max(r.generation for r in members) + 1, tuple(active), reason)
        )
    return plan


LOCK_KEY = 5_203_118_001  # pg_advisory_lock key: one renewal at a time


def alert_lines(plan: list[Renewal]) -> list[str]:
    return [f"ALERT principal binding due: tenant={p.tenant_id} purpose={p.purpose} {p.reason}" for p in plan]


def read_rows(conn: Any) -> list[Row]:
    cur = conn.execute(
        "SELECT role_oid::int, role_name, tenant_id::text, credential_generation, purpose, state, valid_until "
        "FROM bam_guard.principal_bindings ORDER BY tenant_id, purpose, credential_generation"
    )
    return [Row(*r) for r in cur.fetchall()]


def owned_objects(conn: Any, role_name: str) -> int:
    """Objects the old LOGIN owns (must be 0: a principal owns nothing, retiring it must not orphan data)."""
    return int(
        conn.execute(
            "SELECT count(*) FROM pg_shdepend d JOIN pg_roles r ON r.oid = d.refobjid "
            "WHERE r.rolname = %s AND d.deptype = 'o'",
            (role_name,),
        ).fetchone()[0]
    )


def update_routing(out: Path, new: list[tuple[Any, str]], retired_logins: set[str]) -> None:
    """Add the new generations' secret files and routing entries; drop the retired logins' entries and files.
    Atomic replace of routing.json (the runtime hot-reloads it and fails closed on an unreadable file)."""
    path = out / "routing.json"
    config = json.loads(path.read_text())
    secrets_dir = Path(config["secrets_dir"])
    for binding, password in new:
        file = secrets_dir / binding.login
        fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(password)
        config["bindings"].append(
            {
                "tenant_id": str(binding.tenant_id),
                "login": binding.login,
                "database": binding.database,
                "generation": binding.credential_generation,
                "purpose": binding.purpose.value,
            }
        )
    config["bindings"] = [b for b in config["bindings"] if b["login"] not in retired_logins]
    tmp = out / "routing.json.new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(config, handle)
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="/run/routing", help="the routing volume")
    ap.add_argument("--host", default="postgres")
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--db", default="sbam")
    ap.add_argument("--owner", default="sbam")
    ap.add_argument("--valid-days", type=int, default=30, help="validity of a new generation")
    ap.add_argument("--renew-before-days", type=int, default=7, help="renew when a binding expires within this")
    ap.add_argument("--apply", action="store_true", help="renew; without it the run is read-only (--check)")
    ap.add_argument("--backup-path", type=Path, help="directory holding the pre-renewal backup (required with --apply)")
    args = ap.parse_args()
    if not 1 <= args.valid_days <= 90 or not 1 <= args.renew_before_days < args.valid_days:
        print("renew_principals: need 1 <= renew-before-days < valid-days <= 90", file=sys.stderr)
        return 2
    import psycopg

    root_dsn = f"postgresql://postgres:{os.environ['POSTGRES_PASSWORD']}@{args.host}:{args.port}/{args.db}"
    now = datetime.now(UTC)
    with psycopg.connect(root_dsn, autocommit=True) as root:
        if args.apply and not root.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
            print("renew_principals: another renewal is running; nothing done", file=sys.stderr)
            return 3  # session lock: released when this connection closes
        rows = read_rows(root)
        plan = plan_renewals(rows, now, timedelta(days=args.renew_before_days))
        for line in alert_lines(plan):
            print(line)
        if not plan:
            print(f"renew_principals: {len(rows)} bindings, none due within {args.renew_before_days} days")
            return 0
        if not args.apply:
            for p in plan:
                print(
                    f"plan: tenant={p.tenant_id} purpose={p.purpose} -> generation {p.next_generation}, "
                    f"retire {[r.generation for r in p.retire]}"
                )
            return 2
        if args.backup_path is None or not args.backup_path.is_dir() or not any(args.backup_path.iterdir()):
            print("renew_principals: --apply needs an existing, non-empty --backup-path", file=sys.stderr)
            return 2
        blocked = [r.role_name for p in plan for r in p.retire if owned_objects(root, r.role_name)]
        if blocked:
            print(f"renew_principals: refusing, old logins own objects: {blocked}", file=sys.stderr)
            return 2

        from install_privileges import with_install_privileges
        from sbam_api.db.platform_sql import OWNER as platform_owner
        from sbam_api.db.session import make_engine
        from sbam_api.tenancy.principal_lifecycle import PgBackendTerminator
        from sbam_api.tenancy.principal_registry import retire_principal
        from sbam_api.tenancy.principal_sessions import PrincipalPurpose
        from sbam_api.tenancy.provisioning import provision_principal
        from sqlalchemy.engine import make_url

        owner_dsn = f"postgresql://{args.owner}:{os.environ['SBAM_DB_PASSWORD']}@{args.host}:{args.port}/{args.db}"
        sa_url = make_url(owner_dsn).set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
        issued: list[tuple[Any, str]] = []
        valid_until = now + timedelta(days=args.valid_days)
        old = [r for p in plan for r in p.retire]

        def issue() -> None:
            engine = make_engine(sa_url)
            try:
                with engine.begin() as conn:  # one transaction: any failure issues nothing
                    for p in plan:
                        if p.next_generation is None:
                            continue
                        issued.append(
                            provision_principal(
                                conn,
                                tenant_id=uuid.UUID(p.tenant_id),
                                purpose=PrincipalPurpose(p.purpose),
                                generation=p.next_generation,
                                database=args.db,
                                valid_until=valid_until,
                                operation_id=uuid.uuid4(),
                            )
                        )
            finally:
                engine.dispose()

        def retire() -> None:
            engine = make_engine(sa_url)
            try:
                with engine.begin() as conn:
                    for r in old:
                        retire_principal(conn, role_oid=r.role_oid, operation_id=uuid.uuid4())  # one transaction
            finally:
                engine.dispose()

        if any(p.next_generation is not None for p in plan):
            with_install_privileges(root, args.owner, platform_owner, issue)
        # The new generations are committed: publish them BEFORE retiring the old ones, so no request lacks a login.
        update_routing(Path(args.out), issued, set())
        for b, _ in issued:
            print(
                f"issued: tenant={b.tenant_id} purpose={b.purpose.value} "
                f"generation={b.credential_generation} login={b.login}"
            )
        with_install_privileges(root, args.owner, platform_owner, retire)
        terminator = PgBackendTerminator(root_dsn)
        for r in old:
            root.execute(f'ALTER ROLE "{r.role_name}" NOLOGIN')
            terminator.terminate(r.role_name)
            print(f"retired: login={r.role_name} generation={r.generation}")
        update_routing(Path(args.out), [], {r.role_name for r in old})
    print(f"renew_principals: issued {len(issued)}, retired {len(old)}; valid until {valid_until.isoformat()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
