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


def main() -> int:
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
            "status": prev.get("status", "unmigrated"),
            "note": prev.get("note", ""),
        }
    removed = sorted(set(old) - set(found))
    OUT.write_text(json.dumps({"writers": merged, "removed_since_last": removed}, indent=1, sort_keys=True))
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
