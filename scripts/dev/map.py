#!/usr/bin/env python3
"""A one-screen map of server/api and server/workers: every module's own first docstring line, read
straight from its `__init__.py`. Nothing here is written by this tool — it only surfaces what each
module already says about itself, so it can't drift the way a hand-maintained map would
(reconciliation goal, developer-experience mandate: "architecture discovery", "reduce repeated AI
analysis").

    python3 scripts/dev/map.py          # every module, grouped by server/api and server/workers
    python3 scripts/dev/map.py ingest   # only modules whose name or docstring mention "ingest"
    python3 scripts/dev/map.py --stale  # modules whose docstring still says "stub" or "stubs"

A module with no docstring, or an empty one, is printed with `(no module docstring)` rather than
silently skipped — that is itself worth knowing when exploring the codebase.
"""

from __future__ import annotations

import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECTIONS = {
    "server/api": ROOT / "server/api/sbam_api",
    "server/workers": ROOT / "server/workers/sbam_workers",
}
STALE_MARKERS = ("stub until", "stubs until", "stub.", "stubs.")


def _first_line(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "(unreadable)"
    try:
        doc = ast.get_docstring(ast.parse(text))
    except SyntaxError:
        return "(syntax error)"
    if not doc:
        return "(no module docstring)"
    return doc.strip().splitlines()[0].strip()


def modules(section_root: Path) -> list[tuple[str, str]]:
    """(name, first docstring line) for each immediate subpackage, alphabetical."""
    rows: list[tuple[str, str]] = []
    if not section_root.is_dir():
        return rows
    for child in sorted(section_root.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        init = child / "__init__.py"
        rows.append(
            (child.name, _first_line(init) if init.is_file() else "(no __init__.py)")
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "term", nargs="?", help="only modules whose name or docstring contain this"
    )
    parser.add_argument(
        "--stale",
        action="store_true",
        help='only modules whose docstring still says "stub(s)"',
    )
    args = parser.parse_args()
    needle = (args.term or "").lower()
    printed_any = False
    for label, root in SECTIONS.items():
        rows = modules(root)
        if needle:
            rows = [r for r in rows if needle in r[0].lower() or needle in r[1].lower()]
        if args.stale:
            rows = [r for r in rows if any(m in r[1].lower() for m in STALE_MARKERS)]
        if not rows:
            continue
        printed_any = True
        print(f"\n{label}/  ({len(rows)} module(s))")
        width = max(len(name) for name, _ in rows)
        for name, doc in rows:
            print(f"  {name.ljust(width)}  {doc}")
    if not printed_any:
        print("no modules matched")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
