#!/usr/bin/env python3
"""First-party component metadata: purpose, planned architecture, dependencies, verified-against
commit and date, short decision notes, unfinished work — kept machine-readable and small, next to
docs/engineering/manifest.json (a different, coarser layer: repo-governance artifacts like
AGENTS.md or CHANGELOG.md, not source components).

    python3 scripts/ci/component_metadata.py [--root DIR] check
    python3 scripts/ci/component_metadata.py [--root DIR] search QUERY
    python3 scripts/ci/component_metadata.py [--root DIR] show PATH
    python3 scripts/ci/component_metadata.py [--root DIR] update PATH [--purpose TEXT]
        [--owner SLUG] [--planned-architecture TEXT] [--add-decision TEXT [--session TEXT]]
        [--add-unfinished TEXT] [--remove-unfinished TEXT]
    python3 scripts/ci/component_metadata.py [--root DIR] regenerate PATH [--commit SHA]
    python3 scripts/ci/component_metadata.py [--root DIR] remove PATH

The inventory is docs/engineering/components.json (schema: docs/engineering/components.schema.json).
Stdlib only, deterministic, offline except `regenerate`'s default commit (reads local git HEAD).
Exit 0 = ok, 1 = violation or not found, 2 = usage error.

check         The file is valid JSON against the schema, every `path` exists in the repo, every
              `dependencies` entry names another component's `path`, no duplicate `path`.
search QUERY  Components whose path, purpose, planned_architecture, a decision's text or an
              unfinished_work entry contains QUERY (case-insensitive). Prints one line each.
show PATH     The full record for one component, pretty JSON.
update PATH   Create the record if PATH is not yet tracked (then --purpose and --owner are
              required). Each flag sets or appends; omit a flag to leave that field alone.
regenerate PATH   Stamp last_verified_commit (default: `git rev-parse --short HEAD`) and
              last_verified_date (today, UTC) — run this after re-checking a component still
              matches its record.
remove PATH   Delete PATH's record. Not for deleting a component's code; do that first.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

# Isolated Python (-I) deliberately omits the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engineering_metadata import validate_schema

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = "docs/engineering/components.json"
SCHEMA = "docs/engineering/components.schema.json"


def _load(root: Path) -> tuple[dict[str, Any], list[str]]:
    """The parsed file, or the reasons it is unusable (missing, malformed, schema)."""
    components_path, schema_path = root / COMPONENTS, root / SCHEMA
    problems: list[str] = []
    if not components_path.is_file():
        problems.append(f"{COMPONENTS} is missing")
    if not schema_path.is_file():
        problems.append(f"{SCHEMA} is missing")
    if problems:
        return {}, problems
    try:
        data = json.loads(components_path.read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, [f"{COMPONENTS} or {SCHEMA} is not valid JSON: {exc}"]
    problems = validate_schema(data, schema)
    if problems:
        return {}, [f"{COMPONENTS}: {p}" for p in problems]
    return data, []


def _save(root: Path, data: dict[str, Any]) -> None:
    data["components"].sort(key=lambda c: c["path"])
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    (root / COMPONENTS).write_text(text, encoding="utf-8")


def _find(data: dict[str, Any], path: str) -> dict[str, Any] | None:
    return next((c for c in data["components"] if c["path"] == path), None)


def cmd_check(root: Path) -> int:
    data, problems = _load(root)
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    paths = [c["path"] for c in data["components"]]
    seen: set[str] = set()
    for c in data["components"]:
        path = c["path"]
        if path in seen:
            problems.append(f"duplicate path {path}")
        seen.add(path)
        if not (root / path).exists():
            problems.append(f"{path}: no such file or directory in the repo")
        for dep in c.get("dependencies", []):
            if dep not in paths:
                problems.append(
                    f"{path}: dependency {dep!r} is not a tracked component"
                )
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    print(
        f"ok   {len(data['components'])} component(s), all paths exist, all dependencies resolve"
    )
    return 0


def _matches(c: dict[str, Any], needle: str) -> bool:
    haystacks = [c["path"], c["purpose"], c.get("planned_architecture", "")]
    haystacks += [d["text"] for d in c.get("decisions", [])]
    haystacks += c.get("unfinished_work", [])
    return any(needle in h.lower() for h in haystacks)


def cmd_search(root: Path, query: str) -> int:
    data, problems = _load(root)
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    needle = query.lower()
    hits = [c for c in data["components"] if _matches(c, needle)]
    if not hits:
        print(f"no component matches {query!r}")
        return 1
    for c in hits:
        print(f"{c['path']}: {c['purpose']}")
    return 0


def cmd_show(root: Path, path: str) -> int:
    data, problems = _load(root)
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    found = _find(data, path)
    if found is None:
        print(f"no tracked component at {path!r}")
        return 1
    print(json.dumps(found, indent=2, ensure_ascii=False))
    return 0


def cmd_update(root: Path, args: argparse.Namespace) -> int:
    data, problems = _load(root)
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    found = _find(data, args.path)
    if found is None:
        if not args.purpose or not args.owner:
            print(f"new component {args.path!r} needs --purpose and --owner")
            return 2
        found = {"path": args.path, "purpose": args.purpose, "owner": args.owner}
        data["components"].append(found)
    if args.purpose:
        found["purpose"] = args.purpose
    if args.owner:
        found["owner"] = args.owner
    if args.planned_architecture:
        found["planned_architecture"] = args.planned_architecture
    if args.add_decision:
        decision = {"date": date.today().isoformat(), "text": args.add_decision}
        if args.session:
            decision["session"] = args.session
        found.setdefault("decisions", []).append(decision)
    if args.add_unfinished:
        found.setdefault("unfinished_work", []).append(args.add_unfinished)
    if args.remove_unfinished:
        found["unfinished_work"] = [
            u for u in found.get("unfinished_work", []) if u != args.remove_unfinished
        ]
    problems = validate_schema(
        data, json.loads((root / SCHEMA).read_text(encoding="utf-8"))
    )
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    _save(root, data)
    print(f"ok   {args.path} updated")
    return 0


def _head_short_sha(root: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def cmd_regenerate(root: Path, path: str, commit: str | None) -> int:
    data, problems = _load(root)
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    found = _find(data, path)
    if found is None:
        print(f"no tracked component at {path!r}")
        return 1
    sha = commit or _head_short_sha(root)
    if sha is None:
        print("no --commit given and git HEAD is unavailable")
        return 2
    found["last_verified_commit"] = sha
    found["last_verified_date"] = datetime.now(UTC).date().isoformat()
    _save(root, data)
    print(f"ok   {path} stamped {sha} / {found['last_verified_date']}")
    return 0


def cmd_remove(root: Path, path: str) -> int:
    data, problems = _load(root)
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        return 1
    before = len(data["components"])
    data["components"] = [c for c in data["components"] if c["path"] != path]
    if len(data["components"]) == before:
        print(f"no tracked component at {path!r}")
        return 1
    _save(root, data)
    print(f"ok   {path} removed")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="repository root (default: this repo)"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="schema, paths exist, dependencies resolve")
    search = sub.add_parser("search", help="components whose fields contain QUERY")
    search.add_argument("query")
    show = sub.add_parser("show", help="one component's full record")
    show.add_argument("path")
    update = sub.add_parser("update", help="create or edit one component's record")
    update.add_argument("path")
    update.add_argument("--purpose")
    update.add_argument("--owner")
    update.add_argument("--planned-architecture")
    update.add_argument("--add-decision", metavar="TEXT")
    update.add_argument("--session", metavar="TEXT", help="with --add-decision")
    update.add_argument("--add-unfinished", metavar="TEXT")
    update.add_argument("--remove-unfinished", metavar="TEXT")
    regenerate = sub.add_parser("regenerate", help="stamp last_verified_commit/date")
    regenerate.add_argument("path")
    regenerate.add_argument(
        "--commit", metavar="SHA", help="default: git rev-parse --short HEAD"
    )
    remove = sub.add_parser("remove", help="delete a component's record")
    remove.add_argument("path")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        parser.error(f"--root {root} is not a directory")
    if args.command == "check":
        return cmd_check(root)
    if args.command == "search":
        return cmd_search(root, args.query)
    if args.command == "show":
        return cmd_show(root, args.path)
    if args.command == "update":
        return cmd_update(root, args)
    if args.command == "regenerate":
        return cmd_regenerate(root, args.path, args.commit)
    return cmd_remove(root, args.path)


if __name__ == "__main__":
    raise SystemExit(main())
