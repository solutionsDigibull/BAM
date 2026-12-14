#!/usr/bin/env python3
# ruff: noqa: E501
"""Bounded, repeatable measurement of what the fixed-LOGIN row-level-security barrier costs.

The audit saw p95 46 ms (fixed-credential RLS) against 5 ms (explicit predicate) with 1,000
tenants represented and 4 active, and 4.4 ms vs 4.4 ms at 10,000: an outlier that did not recur,
from short runs on one CPU with process launch time included. This removes those confounders:

* connections are opened ONCE per mode and a warm-up is discarded (no launch time in the samples);
* the three modes differ in exactly one factor each:
    A  fixed LOGIN, NO tenant predicate  (the barrier alone decides)       <- the production shape
    B  fixed LOGIN, explicit tenant predicate (barrier AND predicate)       <- isolates the predicate
    C  owner role (bypasses RLS), explicit tenant predicate                 <- the audit's baseline
* each (represented-tenant count x mode) is repeated `--repeats` times with a fresh sample, and the
  spread between repeats is reported next to the percentile (a single p95 means nothing alone);
* EXPLAIN (ANALYZE, BUFFERS) of statement A is captured so the cost can be attributed to a plan node.

Everything runs against the OWNED disposable PostgreSQL only (explicit Unix socket, fixture marker),
in a scratch database it drops afterwards. Read the output with the host load in mind: run it on a
quiet machine and record `loadavg` (it is printed).

    uv run python server/scripts/perf/rls_overhead_bench.py --represented 1000 5000 --repeats 5
"""

import argparse
import json
import os
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
from alembic import command
from psycopg import sql
from sbam_api.db.migrate import config as alembic_config
from sbam_api.db.session import make_engine
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_barriers,
    provision_principal,
    revoke_legacy_runtime,
)
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

SOCKET = "/tmp/bam-q-9adc59-socket"  # noqa: S108 - the exact owned fixture socket


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1)))]


def owned_dsn() -> str:
    dsn = os.environ.get("BAM_FIXED_LOGIN_TEST_DSN")
    if not dsn:
        sys.exit("BAM_FIXED_LOGIN_TEST_DSN names no owned fixture (source pgenv.sh)")
    base = make_url(dsn)
    if base.host is not None or base.query != {"host": SOCKET} or base.database != "labcontrol":
        sys.exit("only the explicit owned qualification Unix socket is accepted")
    with psycopg.connect(dsn) as root:
        marker = root.execute("SELECT current_setting('bam.fixed_login_fixture',true)").fetchone()
        if marker != ("owned-9adc59",):
            sys.exit("not the owned fixture")
    return dsn


def build(
    dsn: str, represented: int, active: int, rows: int
) -> tuple[str, list[tuple[str, uuid.UUID, str]]]:
    """A scratch database with `represented` tenants provisioned and `rows` projects in each of the
    `active` ones. Returns (database name, [(login, tenant, project id)...])."""
    name = f"rlsbench_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(dsn, autocommit=True) as root:
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
        root.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_url(dsn).set(database=name)
    sa_url = url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", sa_url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    engine = make_engine(sa_url, poolclass=NullPool)
    tenants = [uuid.uuid4() for _ in range(represented)]
    until = datetime.now(UTC) + timedelta(hours=2)
    out: list[tuple[str, uuid.UUID, str]] = []
    with engine.begin() as conn:
        install_registry(conn)
        for tenant in tenants:
            conn.exec_driver_sql(
                "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1)",
                (tenant, f"t-{tenant}"),
            )
        # a project-owned hot table: `projects`, `rows` per ACTIVE tenant
        for tenant in tenants[:active]:
            conn.exec_driver_sql(
                "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version,allow_restricted)"
                " SELECT gen_random_uuid(),%s,'p'||g,'IDLE','ACTIVE',1,false FROM generate_series(1,%s) g",
                (tenant, rows),
            )
        install_barriers(conn)
        revoke_legacy_runtime(conn)
        for index, tenant in enumerate(tenants):
            binding, _ = provision_principal(
                conn,
                tenant_id=tenant,
                purpose=PrincipalPurpose.READ,
                generation=1,
                database=name,
                valid_until=until,
                operation_id=uuid.uuid4(),
            )
            if index < active:
                out.append((binding.login, tenant, name))
    engine.dispose()
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as conn:
        conn.execute("ANALYZE")
    return name, out


def sample(
    conn: "psycopg.Connection[tuple[object, ...]]",
    statement: str,
    params: tuple[object, ...],
    n: int,
    warm: int,
) -> list[float]:
    for _ in range(warm):
        conn.execute(statement, params).fetchall()
    out: list[float] = []
    for _ in range(n):
        start = time.perf_counter()
        conn.execute(statement, params).fetchall()
        out.append((time.perf_counter() - start) * 1000)
    return out


def run(dsn: str, represented: int, args: argparse.Namespace) -> dict[str, object]:
    name, active = build(dsn, represented, args.active, args.rows)
    base = make_url(dsn).set(database=name)
    results: dict[str, list[list[float]]] = {"A": [], "B": [], "C": []}
    plan = ""
    try:
        owner = psycopg.connect(base.render_as_string(hide_password=False), autocommit=True)
        conns = [
            (
                tenant,
                psycopg.connect(
                    base.set(username=login).render_as_string(hide_password=False), autocommit=True
                ),
            )
            for login, tenant, _ in active
        ]
        a_stmt = "SELECT id,name FROM sbam.projects ORDER BY name LIMIT 50"
        b_stmt = "SELECT id,name FROM sbam.projects WHERE tenant_id=%s ORDER BY name LIMIT 50"
        for _ in range(args.repeats):
            a = b = c = []
            for tenant, conn in conns:
                a = a + sample(conn, a_stmt, (), args.iterations, args.warmup)
                b = b + sample(conn, b_stmt, (tenant,), args.iterations, args.warmup)
                c = c + sample(owner, b_stmt, (tenant,), args.iterations, args.warmup)
            results["A"].append(a)
            results["B"].append(b)
            results["C"].append(c)
        explain = conns[0][1].execute("EXPLAIN (ANALYZE, BUFFERS, COSTS OFF) " + a_stmt).fetchall()
        plan = "\n".join(str(r[0]) for r in explain)
        for _, conn in conns:
            conn.close()
        owner.close()
    finally:
        with psycopg.connect(dsn, autocommit=True) as root:
            root.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
            for (role,) in root.execute(
                "SELECT rolname FROM pg_roles WHERE rolname LIKE 'bam\\_%' OR rolname LIKE 'sbam\\_%'"
            ).fetchall():
                if role in ("sbam_app",):
                    continue
                try:
                    root.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
                except psycopg.Error:
                    pass
    summary: dict[str, object] = {
        "represented": represented,
        "active": args.active,
        "rows_per_active": args.rows,
    }
    for mode, repeats in results.items():
        p95s = [pct(r, 95) for r in repeats]
        summary[mode] = {
            "p50_ms": round(statistics.median(pct(r, 50) for r in repeats), 3),
            "p95_ms_per_repeat": [round(v, 3) for v in p95s],
            "p95_ms_median": round(statistics.median(p95s), 3),
            "p95_spread_ms": round(max(p95s) - min(p95s), 3),
            "p99_ms_median": round(statistics.median(pct(r, 99) for r in repeats), 3),
            "samples_per_repeat": len(repeats[0]),
        }
    summary["plan_A"] = plan
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--represented", type=int, nargs="+", default=[1000])
    parser.add_argument("--active", type=int, default=4)
    parser.add_argument("--rows", type=int, default=2000)
    parser.add_argument("--iterations", type=int, default=300)
    parser.add_argument("--warmup", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    dsn = owned_dsn()
    report = {
        "loadavg": os.getloadavg(),
        "cpus": os.cpu_count(),
        "runs": [run(dsn, represented, args) for represented in args.represented],
    }
    text = json.dumps(report, indent=1)
    if args.out:
        with open(args.out, "w") as handle:
            handle.write(text)
    print(text)


if __name__ == "__main__":
    main()
