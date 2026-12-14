"""Machine-readable inventory of every function that writes (commit/flush/add/delete/DML).

`docs/implementation/writers.json` keeps one record per writer with its migration status; this
script regenerates the discovered set and merges the existing statuses (never loses a status).
Statuses: unmigrated | declared_intent (write_guard intent declared) | joined (JoinedCustomerCommand)
| exempt (reason required: read-only commit, platform job, test helper).
Usage: python scripts/writer_inventory.py [--check]   (--check fails on unknown/undeclared writers)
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


def discover() -> dict[str, dict[str, object]]:
    found: dict[str, dict[str, object]] = {}
    for base in ROOTS:
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if any(s in rel for s in SKIP):
                continue
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    kinds = writes(node)
                    if kinds:
                        found[f"{rel}::{node.name}"] = {"kinds": kinds, "line": node.lineno}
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
        "operator_tool",
        OPERATOR_TOOL_FILES := (
            "identity/tenant_admin.py",
            "identity/tenant_cli.py",
            "identity/erasure.py",
            "identity/keycloak_erasure.py",
            "identity/repositories/tenant_admin.py",
            "identity/repositories/erasure.py",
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
            "notifications/",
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


def classify(key: str, layer: str) -> str:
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
    found = discover()
    merged = {}
    for key, info in found.items():
        prev = old.get(key, {})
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
                if any(key.split("::")[0].endswith(f) for f in RESTRICTED_JOB_FILES)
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
    removed = sorted(set(old) - set(found))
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
