"""Machine-readable inventory of every function that writes (commit/flush/add/delete/DML).

`docs/implementation/writers.json` keeps one record per writer with its migration status; this
script regenerates the discovered set and merges the existing statuses (never loses a status).
Statuses: unmigrated | declared_intent (write_guard intent declared) | joined (JoinedCustomerCommand)
| exempt (reason required: read-only commit, platform job, test helper).
Usage: python scripts/writer_inventory.py [--check]   (--check fails on unknown/undeclared writers)

Keys are ``path::qualname`` using Python's own __qualname__ convention (``ClassName.method``,
``outer.<locals>.inner`` for a nested closure), with a ``@<line>`` suffix only for the residual
case of two writers sharing the exact same qualname in one file. This disambiguates same-name
methods on different classes and same-name nested closures in different outer functions without
hand-maintained stopgap keys. A previously-tracked entry is matched forward by exact key OR by
(path, line) when the key format for that entry changes between runs, so a hand-curated
status/note is never silently reset just because the keying scheme improved or the file was
edited - see the WARNING this script prints if a classified entry still goes unmatched.
"""

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROOTS = [ROOT / "server/api/sbam_api", ROOT / "server/workers/sbam_workers"]
OUT = ROOT / "docs/implementation/writers.json"
WRITE_ATTRS = {"commit", "add", "add_all", "delete", "merge", "flush", "bulk_save_objects"}
DML_NAMES = {"insert", "update", "delete"}
SKIP = ("migrations/", "/tests/", "db/write_guard.py", "db/tenant_guc.py")


def writes(fn: ast.AST) -> list[str]:
    kinds: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in WRITE_ATTRS:
                kinds.add(f.attr)
            if isinstance(f, ast.Name) and f.id in DML_NAMES:
                kinds.add(f.id)
    return sorted(kinds)


def _qualnames(tree: ast.Module) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Every function/method/nested-closure def, keyed by its Python __qualname__.

    A class method is ``ClassName.method``; a closure nested in a function is
    ``outer.<locals>.inner`` - the same convention Python itself uses, so two methods
    of the same name on different classes, or two same-named closures nested in
    different outer functions, get different qualnames without any extra bookkeeping.
    Only a genuine duplicate (same qualname, same file - e.g. two closures of the same
    name nested directly in the *same* outer scope) can still collide; discover() adds
    a line-number tiebreak for that residual case.
    """
    out: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []

    def visit(node: ast.AST, scope: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, [*scope, child.name])
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                qual = ".".join([*scope, child.name])
                out.append((qual, child))
                visit(child, [*scope, child.name, "<locals>"])
            else:
                visit(child, scope)

    visit(tree, [])
    return out


def discover() -> dict[str, dict[str, object]]:
    found: dict[str, dict[str, object]] = {}
    for base in ROOTS:
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if any(s in rel for s in SKIP):
                continue
            tree = ast.parse(path.read_text())
            writers = [(q, n, writes(n)) for q, n in _qualnames(tree)]
            writers = [(q, n, k) for q, n, k in writers if k]
            dupe_qualnames = {
                q for q in {q for q, _, _ in writers} if sum(1 for q2, _, _ in writers if q2 == q) > 1
            }
            for qualname, node, kinds in writers:
                suffix = f"@{node.lineno}" if qualname in dupe_qualnames else ""
                found[f"{rel}::{qualname}{suffix}"] = {"kinds": kinds, "line": node.lineno}
    return found


# --- classification -----------------------------------------------------------------------------
# Not every writer is a customer command. The category decides WHICH authority and transaction
# contract it must satisfy; an ordered rule list keeps it deterministic and regenerable. The first
# matching rule wins, so more specific rules come first.
CATEGORIES: dict[str, str] = {
    "operator_tool": (
        "Platform operator tool (ADR 0049): runs on the operations host with the owner DSN, writes an "
        "audit row naming the operator, and is NEVER reachable from an API route or a worker "
        "(tests/unit/test_operator_tools_unreachable.py). Not a customer of the central authority."
    ),
    "financial": (
        "Finance gateway: purpose-specific job/service authority (never a tenant COMMAND credential), "
        "complete finance bound, one-use claim, immutable economic identity, append-only correction, "
        "uncertain exposure retained (never released on lease expiry)."
    ),
    "authority": (
        "The central authority itself (sessions, enrollment, revocation, credentials): runs inside "
        "the same-root C0/R0 authority; not itself a customer of it. Single session authority, no "
        "dual-write."
    ),
    "platform_maintenance": (
        "No customer authority exists. Per-tenant restricted JOB iteration where tenant-local, or one "
        "reviewed platform routine where genuinely cross-tenant; bounded, audited, discovery separate "
        "from deletion."
    ),
    "derived_publication": (
        "Derived-state writer: scope/owner/source-version lineage required (missing lineage fails "
        "closed), publication fenced by the source epoch, safe cleanup by exact source."
    ),
    "privileged_admin": (
        "Joined customer command + current admin role in THIS tenant + privileged workspace assurance "
        "policy; business, audit and outbox in one transaction; last-admin and revocation rules."
    ),
    "customer_command": (
        "Joined customer command: current authority held through commit (identity, session, tenant, "
        "project, grants), approved lock order, business+audit+outbox atomic, replay/idempotency, "
        "unknown-commit handling, external effects published only after commit and fenced."
    ),
    "tenant_job": (
        "Tenant background job: JOB principal bound to the workflow run; authority is the run lease, "
        "not a human session; revalidates tenant/project state at commit; idempotent activity writes; "
        "publication of derived output fenced."
    ),
    "primitive": (
        "Repository primitive: has NO independent authority. It must only be reachable from a command "
        "or job that holds one (checked by the command adapter; direct callers are defects)."
    ),
}
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        # A helper that appends to the CALLER's session and has no authority of its own: its only callers are
        # worker activities that hold a run lease (exports/activities.py, llm/store.py). Not maintenance.
        "primitive",
        ("notifications/intent",),
    ),
    (
        # PRE-ACTIVATION, ZERO PRODUCTION CALLERS (79b8dc trace, 2026-12-15): these repositories are referenced only
        # from tests. They hold no authority of their own, and the finance-gateway contract applies when the first
        # production caller lands (finance activation is OFF, owner-gated). NOT a claim that the ledger/metering
        # write path is built: it is not (see docs/security/integration-status.md, finance rows).
        "primitive",
        (
            "accounting/ledger/repository.py",
            "financial_reservations/repository.py",
            "metering/repository.py",
        ),
    ),
    (
        "operator_tool",
        OPERATOR_TOOL_FILES := (
            "identity/tenant_admin.py",
            "identity/tenant_cli.py",
            "identity/erasure.py",
            "identity/keycloak_erasure.py",
            "identity/repositories/tenant_admin.py",
            "identity/repositories/erasure.py",
            "financial_reservations/terminal_admin.py",  # operator CLI, OWNER DSN, audit row in one txn
            "registry/sync.py",  # operator CLI that syncs the platform registry, not a request writer
            "super_admin/admin.py",  # ADR 0049: the only writer of super_admin_grants, owner-DSN only
        ),
    ),
    (
        "financial",
        (
            "/accounting/",
            "financial_reservations",
            "llm_admission",
            "token_budget",
            "/llm/budget",
            "/llm/meter",
            "/metering",
            "usage_",
        ),
    ),
    (
        "authority",
        (
            "identity/authentication_commit",
            "identity/session_gate",
            "identity/session_",
            "identity/repositories/session",
            "identity/repositories/enrollment",
            "identity/repositories/customer_authority",
            "identity/revocation",
            "identity/enrollment",
            "identity/central_",
            "core/auth",
            "tenancy/credential",
        ),
    ),
    (
        "platform_maintenance",
        (
            "cleanup",
            "keycloak_events",
            "derivative_sweep",
            "purge",
            "rekey",
            "idp_sync",
            "platform_",
            "/outbox",
            "dispatch",
            "schedule",
            "email/",
            "notifications/sink",  # the outbox dispatcher's in-app sink (a restricted JOB), not a user route
            "posthog",
            "audit/",
        ),
    ),
    (
        "derived_publication",
        (
            "/knowledge/",
            "/llm/",
            "embed",
            "cognee",
            "/artifacts/",
            "ingest/parsing",
            "ingest/ocr",
            "ingest/relevance",
            "ingest/derived",
            "/registry/",
            "workflow_manifest",
            "/manifest",
        ),
    ),
    (
        "privileged_admin",
        (
            "/masters/",
            "/identity/",
            "/invitations/",
            "/filetypes",
            "/srim_defaults",
            "/admin_",
            "/tenants",
            "/rules",
            "/org",
        ),
    ),
)


# Writers of the nine platform jobs, proven through REAL restricted PostgreSQL identities
# (tests/api/test_platform_jobs_on_postgres.py): tenant JOB principals or the reviewed platform routines.
RESTRICTED_JOB_FILES = (
    "workers/sbam_workers/ingest/cleanup_activities.py",
    "workers/sbam_workers/identity/keycloak_events.py",
    "api/sbam_api/llm/derivative_sweep.py",
    "api/sbam_api/ingest/cleanup.py",
    "api/sbam_api/connections/rekey.py",
    "api/sbam_api/identity/idp_sync.py",
    "api/sbam_api/email/outbox.py",
    "api/sbam_api/notifications/outbox.py",
)

# Routine-gated finance writers: each call is its own transaction under the dedicated FINANCE principal with no
# tenant COMMAND credential, so the finance-principal grant is already an independent authority boundary
# (reviewer 769755 decision, 2026-12-15). Not a claim the gateway is production-ready: activation stays OFF and
# the ledger/metering path is unbuilt. Not part of the nine platform jobs above, so a separate tuple.
RESTRICTED_FINANCE_FILES = ("api/sbam_api/financial_reservations/repositories/routines.py",)


# One function in a file whose siblings belong elsewhere: the key (path::name) decides, not the path.
_FUNCTION_RULES: dict[str, str] = {
    # The audit appender writes on the CALLER's session and has no authority of its own: its 12 production
    # callers are customer-session repositories (step_up, enrollment), run-lease build activities and the
    # per-tenant outbox sweep. The audit tree's other writers stay platform_maintenance.
    "server/api/sbam_api/audit/repository.py::record": "primitive",
}


def classify(key: str, layer: str) -> str:
    if key in _FUNCTION_RULES:
        return _FUNCTION_RULES[key]
    path = key.split("::")[0]
    for category, needles in _RULES:
        if any(n in path for n in needles):
            return category
    if layer == "worker":
        return "tenant_job"
    if path.endswith("/repository.py") or "/repositories/" in path:
        return "primitive"
    return "customer_command"


def summary() -> str:
    """Exact reconciliation: discovered = applicable + exempt; outstanding = applicable - migrated."""
    data = json.loads(OUT.read_text())
    rows = list(data["writers"].values())
    by_status: dict[str, int] = {}
    for row in rows:
        by_status[str(row["status"])] = by_status.get(str(row["status"]), 0) + 1
    exempt = by_status.get("exempt", 0)
    migrated = by_status.get("joined", 0) + by_status.get("restricted_identity", 0)
    applicable = len(rows) - exempt
    lines = [
        f"discovered={len(rows)} exempt={exempt} applicable={applicable} "
        f"migrated(joined|restricted_identity)={migrated} outstanding={applicable - migrated}",
        "by status: " + ", ".join(f"{k}={v}" for k, v in sorted(by_status.items())),
    ]
    cats: dict[str, dict[str, int]] = {}
    for row in rows:
        c = cats.setdefault(str(row["category"]), {})
        c[str(row["status"])] = c.get(str(row["status"]), 0) + 1
    lines += [f"  {c}: {dict(sorted(v.items()))}" for c, v in sorted(cats.items())]
    return "\n".join(lines)


def main() -> int:
    if "--summary" in sys.argv:
        print(summary())
        return 0
    current = json.loads(OUT.read_text()) if OUT.exists() else {"writers": {}}
    old = current["writers"]
    # A key's own format can change between runs (plain funcname -> qualname, a stopgap
    # provisional key -> its real qualname, a line-tiebreak added or dropped) whenever the
    # keying scheme improves or a file is edited. Matching by (path, line) as well as by exact
    # key carries a previously-tracked status/note forward across a key-format change instead
    # of silently resetting it to unmigrated - that was the generator's worst defect.
    by_path_line: dict[tuple[str, int], str] = {}
    for k, v in old.items():
        line = v.get("line")
        if isinstance(line, int):
            by_path_line[(k.split("::")[0], line)] = k
    found = discover()

    def bare_name(qualname_part: str) -> str:
        return qualname_part.split("@")[0].rsplit(".", 1)[-1]

    # Third fallback: an edit elsewhere in the file (even one blank line) shifts every later
    # line number, which defeats the (path, line) match for an otherwise-unchanged function.
    # Rescue that case by the final dotted name component (e.g. "work", "check"), but only
    # when it is unambiguous on BOTH sides - exactly one old entry and one new entry in that
    # file share that bare name - so a real rename/duplicate never gets guessed at.
    old_by_bare: dict[tuple[str, str], list[str]] = {}
    for k in old:
        path, _, rest = k.partition("::")
        old_by_bare.setdefault((path, bare_name(rest)), []).append(k)
    new_by_bare: dict[tuple[str, str], list[str]] = {}
    for k in found:
        path, _, rest = k.partition("::")
        new_by_bare.setdefault((path, bare_name(rest)), []).append(k)

    merged = {}
    matched_old_keys: set[str] = set()
    for key, info in found.items():
        path = key.split("::")[0]
        prev_key = key if key in old else by_path_line.get((path, info["line"]))
        if prev_key is None:
            _, _, rest = key.partition("::")
            bare = bare_name(rest)
            old_candidates = old_by_bare.get((path, bare), [])
            new_candidates = new_by_bare.get((path, bare), [])
            if len(old_candidates) == 1 and len(new_candidates) == 1:
                prev_key = old_candidates[0]
        prev = old.get(prev_key, {}) if prev_key else {}
        if prev_key:
            matched_old_keys.add(prev_key)
        api = key.startswith("server/api/")
        merged[key] = {
            **info,
            "layer": "api" if api else "worker",
            # What bounds this writer TODAY (not final): API request writes run under the interim
            # cursor-level ordered authority guard; worker writes run on the activity tenant's JOB
            # principal (restricted LOGIN) when DB_ROUTING=on. Neither is the final joined boundary.
            "interim_boundary": "request write_guard R2-R5" if api else "tenant JOB principal",
            "category": classify(key, "api" if api else "worker"),
            "status": (
                "restricted_identity"
                if any(
                    key.split("::")[0].endswith(f)
                    for f in (*RESTRICTED_JOB_FILES, *RESTRICTED_FINANCE_FILES)
                )
                and prev.get("status", "unmigrated") == "unmigrated"
                else prev.get("status", "unmigrated")
            ),
            "note": prev.get("note", ""),
        }
    for rec in merged.values():
        if rec["category"] == "operator_tool" and rec["status"] == "unmigrated":
            rec["status"] = "exempt"
            rec["note"] = (
                "operator tool (ADR 0049): audited, unreachable from request paths (tested)"
            )
    removed = sorted(set(old) - matched_old_keys)
    lost_classifications = sorted(
        k for k in removed if old[k].get("status", "unmigrated") != "unmigrated"
    )
    if lost_classifications:
        print(
            f"WARNING: {len(lost_classifications)} previously-classified key(s) did not match "
            "any currently discovered writer (by exact key or by path+line) and will be dropped "
            "from writers.json. If the underlying function still exists, this is a bug in the "
            "matching, not a real removal - verify before committing:",
            file=sys.stderr,
        )
        for k in lost_classifications:
            print(f"  {k}  (was: {old[k].get('status')})", file=sys.stderr)
    by_category: dict[str, dict[str, int]] = {}
    for rec in merged.values():
        row = by_category.setdefault(str(rec["category"]), {})
        row[str(rec["status"])] = row.get(str(rec["status"]), 0) + 1
    OUT.write_text(
        json.dumps(
            {
                "contracts": CATEGORIES,
                "by_category": by_category,
                "writers": merged,
                "removed_since_last": removed,
            },
            indent=1,
            sort_keys=True,
        )
    )
    for name in sorted(by_category):
        print(f"  {name:22} {sum(by_category[name].values()):4}  {by_category[name]}")
    counts: dict[str, int] = {}
    for rec in merged.values():
        counts[str(rec["status"])] = counts.get(str(rec["status"]), 0) + 1
    print(len(merged), "writers", counts, "removed:", len(removed))
    if "--check" in sys.argv:
        bad = [k for k, v in merged.items() if v["status"] == "unmigrated"]
        print(len(bad), "unmigrated")
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
