#!/usr/bin/env python3
"""Postgres connection budget: fail when worst-case connections exceed what the server allows.

Stdlib only. Derives the budget from files, nothing is executed and no database is contacted:

  * compose/*.yaml        postgres max_connections / superuser_reserved_connections (every file that
                          defines a postgres command must carry the same values), worker count
                          (services that merge the `*worker` anchor), API pool env defaults,
                          KC_DB_POOL_MAX_SIZE, SQL_MAX_CONNS
  * compose/postgres/roles.sh   ROLE_CONNECTION_LIMITS
  * server/**             pool defaults, read by regex from core/settings.py, core/health.py,
                          core/build_metrics.py, workers/settings.py (SQLAlchemy's 5 + 10 when a
                          file sets no pool arguments; health.py's engine takes its pool from the
                          `_probe_pool` helper it spreads into make_engine)
  * docs/runbooks/postgres-connection-budget.md   the `Budget inputs` table (vendor allowances,
                          headroom percent, SQLAlchemy defaults)

Worst case = every pool at pool_size + max_overflow at once. Three scenarios are gated: A legacy engine
(DB_ROUTING=off, the default), B API `shadow` with legacy workers, C routing `on` everywhere.

Exit 0 = within budget, 1 = budget exceeded or inconsistent, 2 = a source could not be parsed.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_REPO = Path(__file__).resolve().parents[2]
RUNBOOK = "docs/runbooks/postgres-connection-budget.md"
INPUT_KEYS = (
    "headroom_percent",
    "api_processes",
    "sqlalchemy_default_pool",
    "sqlalchemy_default_overflow",
    "temporal_stores",
    "temporal_default_max_conns",
    "temporal_schema_job",
    "keycloak_default_pool_max",
    "langfuse_connections",
    "owner_role_connections",
    "platform_engine_connections",
)


class ParseError(Exception):
    """A source file did not contain what the checker needs (exit 2)."""


@dataclass
class Inputs:
    max_connections: int
    reserved: int
    workers: int
    api_pool: int
    api_overflow: int
    health_pool: int
    health_overflow: int
    gauge_pool: int
    gauge_overflow: int
    worker_pool: int
    worker_overflow: int
    api_routing_budget: int
    worker_routing_budget: int
    temporal_max_conns: int
    keycloak_pool: int
    role_limits: dict[str, int]
    table: dict[str, int]
    problems: list[str] = field(
        default_factory=list
    )  # inconsistencies found while parsing


@dataclass
class Scenario:
    name: str
    rows: list[tuple[str, int]]
    sbam_app: int  # demand on the shared runtime role (legacy engines only)

    @property
    def total(self) -> int:
        return sum(n for _, n in self.rows)


# --- parsing ---------------------------------------------------------------------------------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ParseError(f"cannot read {path}: {exc.strerror}") from None


def service_blocks(text: str) -> dict[str, str]:
    """Top-level `services:` entries of a compose file as name -> raw block text (no YAML parser)."""
    blocks: dict[str, list[str]] = {}
    section, current = "", None
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            section = line.split(":", 1)[0]
            current = None
            continue
        if section != "services":
            continue
        match = re.match(r"^  ([A-Za-z0-9_.-]+):(?:\s|$)", line)
        if match:
            current = match.group(1)
            blocks[current] = []
        elif current is not None:
            blocks[current].append(line)
    return {name: "\n".join(lines) for name, lines in blocks.items()}


def _int(pattern: str, text: str, what: str) -> int:
    match = re.search(pattern, text)
    if not match:
        raise ParseError(f"{what}: pattern {pattern!r} not found")
    return int(match.group(1))


def _call_args(text: str, func: str) -> str | None:
    """Text of the first `func(...)` call (balanced parentheses), or None."""
    start = text.find(f"{func}(")
    if start < 0:
        return None
    depth, i = 0, start + len(func)
    for j in range(i, len(text)):
        depth += text[j] == "("
        depth -= text[j] == ")"
        if depth == 0:
            return text[i : j + 1]
    return None


def _literal(name: str, text: str, what: str) -> int | None:
    """Integer written for `name` as `name=N` or `"name": N`; None when `name` is absent. A name
    present with a non-literal value is an error: guessing would hide the real pool."""
    if not re.search(rf"\b{name}\b", text):
        return None
    match = re.search(rf"""\b{name}["']?\s*[:=]\s*(\d+)\b""", text)
    if not match:
        raise ParseError(f"{what}: {name} is not an integer literal")
    return int(match.group(1))


def _function_body(text: str, name: str) -> str | None:
    """Source of the top-level `def name(...)` up to the next top-level statement, or None."""
    match = re.search(rf"^def {name}\(.*?(?=^\S)", text + "\n#", re.M | re.S)
    return match.group(0) if match else None


def _call_pool(
    text: str, func: str, default: tuple[int, int], what: str
) -> tuple[int, int]:
    """(pool_size, max_overflow) the first `func(...)` call builds: from its own arguments, or from
    the `**helper(...)` it spreads (health.py builds its engine through `_probe_pool`). Arguments
    that are written nowhere mean SQLAlchemy's defaults; arguments that cannot be resolved fail."""
    args = _call_args(text, func)
    if args is None:
        raise ParseError(f"{what}: no {func}(...) call found")
    source = args
    for helper in re.findall(r"\*\*\s*(\w+)\(", args):
        body = _function_body(text, helper)
        if body is None:
            raise ParseError(f"{what}: cannot resolve **{helper}(...) in the {func}(...) call")
        source += "\n" + body
    pool = _literal("pool_size", source, what)
    overflow = _literal("max_overflow", source, what)
    return (default[0] if pool is None else pool, default[1] if overflow is None else overflow)


def _setting_default(text: str, name: str) -> int | None:
    match = re.search(
        rf"^\s*{name}\s*:\s*int\s*=\s*(?:Field\(\s*default\s*=\s*)?(\d+)", text, re.M
    )
    return int(match.group(1)) if match else None


def parse_table(text: str) -> dict[str, int]:
    match = re.search(
        r"<!-- pg-budget:inputs -->(.*?)<!-- /pg-budget:inputs -->", text, re.S
    )
    if not match:
        raise ParseError(f"{RUNBOOK}: `pg-budget:inputs` table markers not found")
    table: dict[str, int] = {}
    for row in match.group(1).splitlines():
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        if (
            len(cells) >= 2
            and re.fullmatch(r"[a-z_]+", cells[0])
            and cells[1].isdigit()
        ):
            table[cells[0]] = int(cells[1])
    missing = [k for k in INPUT_KEYS if k not in table]
    if missing:
        raise ParseError(f"{RUNBOOK}: missing input rows: {', '.join(missing)}")
    return table


def parse_postgres_flags(compose_dir: Path) -> tuple[int, int, list[str]]:
    """max_connections and reserved slots; every compose file with a postgres command must agree."""
    found: dict[str, tuple[int | None, int | None]] = {}
    for path in sorted(compose_dir.glob("compose*.yaml")):
        block = service_blocks(_read(path)).get("postgres")
        if block is None or not re.search(r"^    command:", block, re.M):
            continue
        mc = re.search(r"max_connections=(\d+)", block)
        rs = re.search(r"superuser_reserved_connections=(\d+)", block)
        found[path.name] = (
            int(mc.group(1)) if mc else None,
            int(rs.group(1)) if rs else None,
        )
    if "compose.yaml" not in found:
        raise ParseError(
            "compose/compose.yaml: postgres has no `command:` carrying the connection flags"
        )
    problems: list[str] = []
    base = found["compose.yaml"]
    for name, (mc, rs) in found.items():
        if mc is None or rs is None:
            problems.append(
                f"{name}: postgres command lacks max_connections/superuser_reserved_connections"
            )
        elif (mc, rs) != base:
            problems.append(
                f"{name}: postgres flags {mc}/{rs} differ from compose.yaml {base[0]}/{base[1]}"
            )
    if base[0] is None or base[1] is None:
        raise ParseError(
            "compose/compose.yaml: postgres command lacks max_connections or superuser_reserved_connections"
        )
    return base[0], base[1], problems


# Roles that must NOT carry a CONNECTION LIMIT because their real ceiling is unmeasured. Temporal: every service opens
# its own pool per store; a cap of 45 (the modelled 2 x 20 + 1) was exceeded in CI on 2026-12-10. Cap it only after
# measuring pg_stat_activity on a running stack.
UNCAPPED_ROLES = frozenset({"temporal"})


def parse_role_limits(path: Path) -> dict[str, int]:
    match = re.search(r'^ROLE_CONNECTION_LIMITS="([^"]*)"', _read(path), re.M)
    if not match:
        raise ParseError(f"{path}: ROLE_CONNECTION_LIMITS not found")
    limits: dict[str, int] = {}
    for entry in match.group(1).split():
        role, _, value = entry.partition("=")
        if not value.isdigit():
            raise ParseError(f"{path}: bad ROLE_CONNECTION_LIMITS entry {entry!r}")
        limits[role] = int(value)
    return limits


def load_inputs(repo: Path) -> Inputs:
    compose_dir = repo / "compose"
    table = parse_table(_read(repo / RUNBOOK))
    max_conn, reserved, problems = parse_postgres_flags(compose_dir)
    compose = _read(compose_dir / "compose.yaml")
    blocks = service_blocks(compose)

    workers = sorted(n for n, b in blocks.items() if re.search(r"<<:\s*\*worker\b", b))
    if not workers:
        raise ParseError("compose/compose.yaml: no service merges the `*worker` anchor")
    for name in [*workers, "sbam-api"]:
        if re.search(r"^\s+(replicas|scale):", blocks.get(name, ""), re.M):
            problems.append(
                f"{name}: replicas/scale set; the table assumes one process per service"
            )
    for name in workers:
        if re.search(r"\bDATABASE_(POOL_SIZE|MAX_OVERFLOW)\b", blocks[name]):
            problems.append(
                f"{name}: sets its own DATABASE_POOL_SIZE/DATABASE_MAX_OVERFLOW; "
                "the budget models one pool for all workers (the *worker-env anchor)"
            )

    sql_default = (
        table["sqlalchemy_default_pool"],
        table["sqlalchemy_default_overflow"],
    )
    core = repo / "server/api/sbam_api/core"
    settings = _read(core / "settings.py")
    api = blocks.get("sbam-api", "")
    api_pool = _env_default(api, "DATABASE_POOL_SIZE") or _setting_default(
        settings, "database_pool_size"
    )
    api_over = _env_default(api, "DATABASE_MAX_OVERFLOW") or _setting_default(
        settings, "database_max_overflow"
    )
    api_budget = _setting_default(settings, "db_routing_connection_budget")
    if api_pool is None or api_over is None or api_budget is None:
        raise ParseError(
            "core/settings.py: database_pool_size / database_max_overflow / db_routing_connection_budget"
        )
    health = _call_pool(
        _read(core / "health.py"), "make_engine", sql_default, "core/health.py"
    )
    gauge = _call_pool(
        _read(core / "build_metrics.py"),
        "make_engine",
        sql_default,
        "core/build_metrics.py",
    )

    wsettings = _read(repo / "server/workers/sbam_workers/settings.py")
    worker_env = compose.split("environment: &worker-env", 1)[-1].split(
        "depends_on:", 1
    )[0]
    w_pool = _env_default(worker_env, "DATABASE_POOL_SIZE")
    w_over = _env_default(worker_env, "DATABASE_MAX_OVERFLOW")
    if w_pool is None:
        w_pool = _setting_default(wsettings, "database_pool_size")
    if w_over is None:
        w_over = _setting_default(wsettings, "database_max_overflow")
    w_budget = _setting_default(wsettings, "db_routing_connection_budget")
    if w_budget is None:
        raise ParseError("workers/settings.py: db_routing_connection_budget")

    temporal = blocks.get("temporal", "")
    temporal_conns = (
        _env_value(temporal, "SQL_MAX_CONNS") or table["temporal_default_max_conns"]
    )
    keycloak_pool = (
        _env_value(blocks.get("keycloak", ""), "KC_DB_POOL_MAX_SIZE")
        or table["keycloak_default_pool_max"]
    )
    if _env_value(blocks.get("keycloak", ""), "KC_DB_POOL_MAX_SIZE") is None:
        problems.append(
            "keycloak: KC_DB_POOL_MAX_SIZE not set; using the version default from the table"
        )

    return Inputs(
        max_connections=max_conn,
        reserved=reserved,
        workers=len(workers),
        api_pool=api_pool,
        api_overflow=api_over,
        health_pool=health[0],
        health_overflow=health[1],
        gauge_pool=gauge[0],
        gauge_overflow=gauge[1],
        worker_pool=sql_default[0] if w_pool is None else w_pool,
        worker_overflow=sql_default[1] if w_over is None else w_over,
        api_routing_budget=api_budget,
        worker_routing_budget=w_budget,
        temporal_max_conns=temporal_conns,
        keycloak_pool=keycloak_pool,
        role_limits=parse_role_limits(compose_dir / "postgres/roles.sh"),
        table=table,
        problems=problems,
    )


def _env_value(block: str, key: str) -> int | None:
    match = re.search(rf"^\s+{key}:\s*[\"']?(\d+)[\"']?\s*(?:#.*)?$", block, re.M)
    return int(match.group(1)) if match else None


def _env_default(block: str, key: str) -> int | None:
    """Default N of `KEY: ${ANY_VAR:-N}`; the variable may be named differently from the key
    (workers read `DATABASE_POOL_SIZE` from `WORKER_DATABASE_POOL_SIZE`, so the API's setting in
    compose/.env cannot size them)."""
    match = re.search(rf"^\s+{key}:\s*\$\{{[A-Za-z0-9_]+:-(\d+)\}}", block, re.M)
    return int(match.group(1)) if match else None


# --- evaluation ------------------------------------------------------------------------------


def scenarios(i: Inputs) -> list[Scenario]:
    t = i.table
    procs = t["api_processes"]
    api_legacy = i.api_pool + i.api_overflow
    health = i.health_pool + i.health_overflow
    gauge = i.gauge_pool + i.gauge_overflow
    api_sidecars = health + gauge  # engines on DATABASE_URL in every mode
    worker_legacy = i.worker_pool + i.worker_overflow
    platform = t["platform_engine_connections"]
    fixed = [
        (
            "Temporal",
            t["temporal_stores"] * i.temporal_max_conns + t["temporal_schema_job"],
        ),
        ("Keycloak", i.keycloak_pool),
        ("Langfuse", t["langfuse_connections"]),
        ("sbam owner (migrate, seed)", t["owner_role_connections"]),
    ]
    n = i.workers
    legacy_api = procs * (api_legacy + api_sidecars)
    a = Scenario(
        "A legacy (default)",
        [
            (
                f"API {procs} x ({api_legacy} + health {health} + gauge {gauge})",
                legacy_api,
            ),
            (f"workers {n} x {worker_legacy}", n * worker_legacy),
            *fixed,
        ],
        sbam_app=legacy_api + n * worker_legacy,
    )
    b = Scenario(
        "B API shadow, workers legacy",
        [
            (
                f"API {procs} x (routed {i.api_routing_budget} + legacy {api_legacy + api_sidecars} + platform {platform})",
                procs * (i.api_routing_budget + api_legacy + api_sidecars + platform),
            ),
            (f"workers {n} x {worker_legacy}", n * worker_legacy),
            *fixed,
        ],
        sbam_app=legacy_api + n * worker_legacy,
    )
    c = Scenario(
        "C routing on everywhere",
        [
            (
                f"API {procs} x (routed {i.api_routing_budget} + health/gauge {api_sidecars} + platform {platform})",
                procs * (i.api_routing_budget + api_sidecars + platform),
            ),
            (
                f"workers {n} x (routed {i.worker_routing_budget} + platform {platform})",
                n * (i.worker_routing_budget + platform),
            ),
            *fixed,
        ],
        sbam_app=procs * api_sidecars,
    )
    return [a, b, c]


def headroom(slots: int, percent: int) -> int:
    return math.ceil(slots * percent / 100)


def usable(max_connections: int, reserved: int, percent: int) -> int:
    slots = max_connections - reserved
    return slots - headroom(slots, percent)


def minimum_max_connections(demand: int, reserved: int, percent: int) -> int:
    value = demand + reserved
    while usable(value, reserved, percent) < demand:
        value += 1
    return value


def evaluate(i: Inputs) -> tuple[list[str], list[str]]:
    """(report lines, failures)."""
    pct = i.table["headroom_percent"]
    slots = i.max_connections - i.reserved
    allowed = usable(i.max_connections, i.reserved, pct)
    out = [
        f"max_connections={i.max_connections}  superuser_reserved={i.reserved}  ordinary slots={slots}  "
        f"headroom={pct}% ({headroom(slots, pct)})  usable={allowed}",
        "",
    ]
    fails = list(i.problems)
    for sc in scenarios(i):
        out.append(f"{sc.name}")
        for label, n in sc.rows:
            out.append(f"    {n:4d}  {label}")
        verdict = "ok" if sc.total <= allowed else "OVER"
        need = minimum_max_connections(sc.total, i.reserved, pct)
        out.append(
            f"    ----  total {sc.total}, usable {allowed}, margin {allowed - sc.total}: {verdict} "
            f"(smallest max_connections that passes: {need})"
        )
        out.append("")
        if sc.total > allowed:
            fails.append(
                f"scenario {sc.name}: worst case {sc.total} > usable {allowed}"
            )
        limit = i.role_limits.get("sbam_app")
        if limit is None:
            fails.append("roles.sh: no sbam_app connection limit")
        elif limit < sc.sbam_app:
            fails.append(
                f"scenario {sc.name}: sbam_app demand {sc.sbam_app} > role limit {limit}"
            )
    t = i.table
    role_need = {
        "temporal": t["temporal_stores"] * i.temporal_max_conns
        + t["temporal_schema_job"],
        "keycloak": i.keycloak_pool,
        "langfuse": t["langfuse_connections"],
        "sbam": t["owner_role_connections"],
    }
    for role, need in role_need.items():
        limit = i.role_limits.get(role)
        if role in UNCAPPED_ROLES:
            if limit is not None:
                fails.append(
                    f"role {role}: has a limit of {limit}, but its ceiling is unmeasured (see UNCAPPED_ROLES)"
                )
            continue
        if limit is None:
            fails.append(f"roles.sh: no connection limit for {role}")
        elif limit < need:
            fails.append(f"role {role}: demand {need} > role limit {limit}")
    total_limits = sum(i.role_limits.values())
    out.append(
        f"Role limits {i.role_limits}: sum {total_limits} + reserved {i.reserved} = {total_limits + i.reserved}"
        f" vs max_connections {i.max_connections}"
    )
    if total_limits + i.reserved > i.max_connections:
        fails.append(
            f"sum of role limits {total_limits} + reserved {i.reserved} exceeds max_connections"
        )
    out.append(
        "Tenant LOGIN roles (routing) have no per-role limit; bounded by the per-process budgets above."
    )
    out.append(
        f"Uncapped on purpose: {', '.join(sorted(UNCAPPED_ROLES))} (modelled demand is a floor, not a ceiling; "
        "the real stack was seen above it)."
    )
    return out, fails


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--repo",
        type=Path,
        default=DEFAULT_REPO,
        help="repository root (default: this checkout)",
    )
    args = parser.parse_args(argv)
    try:
        inputs = load_inputs(args.repo)
    except ParseError as exc:
        print(f"pg-budget: cannot determine the budget: {exc}", file=sys.stderr)
        return 2
    report, fails = evaluate(inputs)
    print("\n".join(report))
    if fails:
        print("\npg-budget: FAILED")
        for item in fails:
            print(f"  - {item}")
        return 1
    print("\npg-budget: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
