#!/usr/bin/env python3
"""Engineering metadata checker: keeps the repo's decision/handoff/ownership records present and current.

    python3 scripts/ci/engineering_metadata.py [--root DIR] check [--base REF] [--allow-missing-removable]
    python3 scripts/ci/engineering_metadata.py [--root DIR] strip [--apply]
    python3 scripts/ci/engineering_metadata.py [--root DIR] verify-removable
    python3 scripts/ci/engineering_metadata.py [--root DIR] inspect PATH
    python3 scripts/ci/engineering_metadata.py [--root DIR] search TERM
    python3 scripts/ci/engineering_metadata.py [--root DIR] update PATH --field FIELD --value VALUE
    python3 scripts/ci/engineering_metadata.py [--root DIR] regenerate

The inventory is docs/engineering/manifest.json (schema: docs/engineering/manifest.schema.json). Stdlib only,
deterministic, offline. Exit 0 = ok, 1 = violation, 2 = usage error.

check              The manifest is valid, required artifacts exist, each artifact's named validator passes.
                   With --base REF (git only): if the diff vs REF touches server/, compose/ or client/src/,
                   CHANGELOG.md must change too, unless a commit message in REF..HEAD or the PR description
                   (env METADATA_PR_BODY) carries the marker `[skip-changelog]`. No REF, no git or an
                   unresolvable REF skips the freshness rule; it never fails.
strip              Lists the artifacts marked removable. --apply deletes exactly those files, nothing else.
verify-removable   Proves the layer is removable: nothing outside the removable set (and outside docs/) reads
                   a removable path, no Docker build input changes, and a stripped copy in a temp dir still
                   passes `check --allow-missing-removable`, compiles and passes the repository standards.
inspect            One artifact's full row, whether it exists on disk, and whether its validator passes now.
search             Rows whose path, kind, owner, update_when or validate contain TERM (case-insensitive).
update             Change one field (kind, required, removable, owner, update_when, validate) of one row.
                   Refuses a value `check` would then reject, and refuses to touch a core artifact's
                   kind/required/removable away from what load_manifest's own invariant demands.
regenerate         Rewrite the manifest with canonical formatting (sorted by path), changing no value.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

MANIFEST = "docs/engineering/manifest.json"
SCHEMA = "docs/engineering/manifest.schema.json"
SELF = "scripts/ci/engineering_metadata.py"
CHANGELOG = "CHANGELOG.md"

# Rows every manifest must carry, required and not removable (tools and this checker depend on them).
CORE_ARTIFACTS = {
    "AGENTS.md": "agent-rules",
    CHANGELOG: "changelog",
    ".github/CODEOWNERS": "ownership",
    "docs/adr": "decision",
    "docs/engineering/README.md": "agent-rules",
    MANIFEST: "state",
    SCHEMA: "state",
    SELF: "state",
}
# No removable artifact may match any of these, whatever the manifest says.
PROTECTED = (*CORE_ARTIFACTS, ".github/pull_request_template.md", "Makefile")

FRESHNESS_TRIGGERS = ("server/", "compose/", "client/src/")
SKIP_MARKER = "[skip-changelog]"
PR_BODY_ENV = "METADATA_PR_BODY"

# verify-removable: the code that must never read a removable path.
SCAN_DIRS = ("server/", "client/", "compose/", "scripts/", ".github/")
SCAN_NAMES = {"Makefile", "pyproject.toml", "package.json", ".dockerignore"}
SCAN_MAX_BYTES = 2 * 1024 * 1024

OWNER = re.compile(r"^(@[A-Za-z0-9][A-Za-z0-9-]*(/[A-Za-z0-9._-]+)?|[^@\s]+@[^@\s]+\.[^@\s]+)$")
ADR_FILE = re.compile(r"^(\d{4})-[a-z0-9-]+\.md$")
CHANGELOG_H2 = re.compile(
    r"^## (Unreleased|\[?\d+\.\d+\.\d+[^\]\s]*\]?( - \d{4}-\d{2}-\d{2})?)\s*$"
)


# ---------------------------------------------------------------------------------------------------
# repository files


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
        )
    except OSError:  # git not installed
        return None


def _is_git_root(root: Path) -> bool:
    top = _git(root, "rev-parse", "--show-toplevel")
    return (
        top is not None
        and top.returncode == 0
        and Path(top.stdout.strip()).resolve() == root.resolve()
    )


def repo_files(root: Path) -> list[str]:
    """Files git tracks or would track (not ignored); a plain directory walk outside a git root."""
    names: list[str] = []
    if _is_git_root(root):
        out = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        if out is not None and out.returncode == 0:
            names = [n for n in out.stdout.split("\0") if n]
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            linked = [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]
            for name in [*filenames, *linked]:  # a symlink to a directory is one entry, as in git
                names.append(os.path.relpath(os.path.join(dirpath, name), root))
    return sorted({n.replace(os.sep, "/") for n in names if os.path.lexists(root / n)})


def has_glob(pattern: str) -> bool:
    return any(c in pattern for c in "*?[")


def _glob_regex(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def match_files(pattern: str, files: list[str]) -> list[str]:
    """Files an artifact path covers: the file itself, everything under a directory, or a glob's matches."""
    if not has_glob(pattern):
        base = pattern.rstrip("/")
        return [f for f in files if f == base or f.startswith(base + "/")]
    regex = _glob_regex(pattern.rstrip("/"))
    hits = []
    for f in files:
        parts = f.split("/")
        candidates = ["/".join(parts[: i + 1]) for i in range(len(parts))]
        if any(regex.match(c) for c in candidates):
            hits.append(f)
    return hits


# ---------------------------------------------------------------------------------------------------
# manifest: JSON-schema subset


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return False


def validate_schema(value: Any, schema: dict[str, Any], where: str = "$") -> list[str]:
    """Subset of JSON Schema: type, const, enum, required, properties, additionalProperties (false),
    items, minItems, minLength, maxLength, pattern."""
    problems: list[str] = []
    expected = schema.get("type")
    if expected is not None and not _type_ok(value, expected):
        return [f"{where}: expected {expected}, got {type(value).__name__}"]
    if "const" in schema and value != schema["const"]:
        problems.append(f"{where}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{where}: {value!r} is not one of {', '.join(map(str, schema['enum']))}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            problems.append(f"{where}: shorter than {schema['minLength']} characters")
        if len(value) > schema.get("maxLength", len(value)):
            problems.append(f"{where}: longer than {schema['maxLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            problems.append(f"{where}: does not match {schema['pattern']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            problems.append(f"{where}: needs at least {schema['minItems']} item(s)")
        if "items" in schema:
            for i, item in enumerate(value):
                problems.extend(validate_schema(item, schema["items"], f"{where}[{i}]"))
    if isinstance(value, dict):
        props: dict[str, Any] = schema.get("properties", {})
        problems.extend(
            f"{where}: missing '{k}'" for k in schema.get("required", []) if k not in value
        )
        if schema.get("additionalProperties") is False:
            problems.extend(
                f"{where}: unknown field '{k}'" for k in sorted(value) if k not in props
            )
        for key, sub in props.items():
            if key in value:
                problems.extend(validate_schema(value[key], sub, f"{where}.{key}"))
    return problems


def load_manifest(root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """The manifest's artifact rows, or the reasons it is unusable (missing, malformed, schema, semantics)."""
    manifest_path, schema_path = root / MANIFEST, root / SCHEMA
    problems: list[str] = []
    if not manifest_path.is_file():
        problems.append(f"{MANIFEST} is missing")
    if not schema_path.is_file():
        problems.append(f"{SCHEMA} is missing")
    if problems:
        return [], problems
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [], [f"{MANIFEST} or {SCHEMA} is not valid JSON: {exc}"]
    problems = validate_schema(manifest, schema)
    if problems:
        return [], [f"{MANIFEST}: {p}" for p in problems]
    rows: list[dict[str, Any]] = manifest["artifacts"]
    seen: set[str] = set()
    for row in rows:
        path = row["path"]
        if path in seen:
            problems.append(f"{MANIFEST}: duplicate path {path}")
        seen.add(path)
        if path.startswith("/") or ".." in path.split("/") or "\\" in path:
            problems.append(f"{MANIFEST}: path must be repo-relative with no '..': {path}")
    for path, kind in CORE_ARTIFACTS.items():
        row = next((r for r in rows if r["path"] == path), None)
        if row is None:
            problems.append(f"{MANIFEST}: core artifact {path} has no row")
        elif row["kind"] != kind or not row["required"] or row["removable"]:
            problems.append(f"{MANIFEST}: {path} must be kind {kind}, required, not removable")
    return rows, problems


def artifact_files(rows: list[dict[str, Any]], files: list[str]) -> dict[str, list[str]]:
    return {row["path"]: match_files(row["path"], files) for row in rows}


def removable_overlaps(rows: list[dict[str, Any]], matched: dict[str, list[str]]) -> list[str]:
    """A removable artifact must not cover files of a kept artifact or a protected path."""
    problems: list[str] = []
    protected: set[str] = set()
    for pattern in PROTECTED:
        protected.update(match_files(pattern, sorted({f for fs in matched.values() for f in fs})))
    keep: dict[str, str] = {}
    for row in rows:
        if not row["removable"]:
            for f in matched[row["path"]]:
                keep.setdefault(f, row["path"])
    for row in rows:
        if not row["removable"]:
            continue
        for f in matched[row["path"]]:
            if f in protected:
                problems.append(f"removable {row['path']} covers protected file {f}")
            elif f in keep:
                problems.append(f"removable {row['path']} covers {f}, which belongs to {keep[f]}")
    return problems


# ---------------------------------------------------------------------------------------------------
# validators


def _read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8", errors="replace")


def v_exists(root: Path, path: str, matched: list[str], files: list[str]) -> list[str]:
    return [] if matched else [f"{path}: nothing exists at this path"]


def v_nonempty(root: Path, path: str, matched: list[str], files: list[str]) -> list[str]:
    if not matched:
        return [f"{path}: nothing exists at this path"]
    return [f"{f}: file is empty" for f in matched if not _read(root, f).strip()]


def v_adr_index(root: Path, path: str, matched: list[str], files: list[str]) -> list[str]:
    if has_glob(path):
        return [f"{path}: adr-index needs a plain directory path"]
    base = path.rstrip("/")
    names = {
        f.rsplit("/", 1)[-1]
        for f in matched
        if "/" not in f[len(base) + 1 :] and ADR_FILE.match(f.rsplit("/", 1)[-1])
    }
    problems: list[str] = []
    if not names:
        return [f"{base}: no NNNN-slug.md decision records"]
    numbers: dict[str, list[str]] = {}
    for name in sorted(names):
        numbers.setdefault(name[:4], []).append(name)
    problems.extend(
        f"{base}: duplicate ADR number {n}: {', '.join(v)}"
        for n, v in numbers.items()
        if len(v) > 1
    )
    index = f"{base}/README.md"
    if index not in files:
        return [*problems, f"{index} (the decision index) is missing"]
    listed = set(re.findall(r"\]\((\d{4}-[a-z0-9-]+\.md)\)", _read(root, index)))
    problems.extend(f"{base}/{n}: not listed in {index}" for n in sorted(names - listed))
    problems.extend(f"{index}: lists {n}, which does not exist" for n in sorted(listed - names))
    return problems


def v_changelog_format(root: Path, path: str, matched: list[str], files: list[str]) -> list[str]:
    if len(matched) != 1:
        return [f"{path}: changelog-format needs exactly one file"]
    lines = _read(root, matched[0]).splitlines()
    first = next((ln for ln in lines if ln.strip()), "")
    problems: list[str] = []
    if first.strip() != "# Changelog":
        problems.append(f"{matched[0]}: first heading must be '# Changelog'")
    sections = [(n, ln) for n, ln in enumerate(lines, 1) if ln.startswith("## ")]
    if not sections:
        problems.append(f"{matched[0]}: no '## Unreleased' or '## x.y.z' section")
    titles = [ln for _, ln in sections]
    for number, heading in sections:
        if not CHANGELOG_H2.match(heading):
            problems.append(
                f"{matched[0]}:{number}: heading '{heading}' is not Unreleased or x.y.z"
            )
    if len(set(titles)) != len(titles):
        problems.append(f"{matched[0]}: duplicate section headings")
    if "## Unreleased" in titles and titles[0] != "## Unreleased":
        problems.append(f"{matched[0]}: '## Unreleased' must be the first section (newest first)")
    return problems


def v_codeowners(root: Path, path: str, matched: list[str], files: list[str]) -> list[str]:
    if len(matched) != 1:
        return [f"{path}: codeowners needs exactly one file"]
    problems: list[str] = []
    patterns: list[str] = []
    for number, raw in enumerate(_read(root, matched[0]).splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        pattern, *owners = line.split()
        patterns.append(pattern.strip("/"))
        if not owners:
            problems.append(f"{matched[0]}:{number}: rule '{pattern}' has no owner")
        problems.extend(
            f"{matched[0]}:{number}: '{o}' is not @user, @org/team or an email"
            for o in owners
            if not OWNER.match(o)
        )
    if not patterns:
        problems.append(f"{matched[0]}: no ownership rules")
    layer = MANIFEST
    if layer in files and not any(
        p in ("*", "**") or layer == p or layer.startswith(p + "/") for p in patterns
    ):
        problems.append(f"{matched[0]}: no rule covers {layer} (add /docs/engineering/)")
    return problems


Validator = Callable[[Path, str, list[str], list[str]], list[str]]
VALIDATORS: dict[str, Validator] = {
    "exists": v_exists,
    "nonempty": v_nonempty,
    "adr-index": v_adr_index,
    "changelog-format": v_changelog_format,
    "codeowners": v_codeowners,
}


def check_artifacts(root: Path, allow_missing_removable: bool) -> tuple[list[str], list[str], int]:
    """(manifest problems, artifact problems, artifact count)."""
    rows, manifest_problems = load_manifest(root)
    if not rows:
        return manifest_problems, [], 0
    files = repo_files(root)
    matched = artifact_files(rows, files)
    problems = removable_overlaps(rows, matched)
    for row in rows:
        path, found = row["path"], matched[row["path"]]
        if not found:
            if allow_missing_removable and row["removable"]:
                continue
            what = (
                "required artifact missing"
                if row["required"]
                else "stale manifest row (path is gone)"
            )
            problems.append(f"{what}: {path} ({row['kind']}, owner {row['owner']})")
            continue
        problems.extend(VALIDATORS[row["validate"]](root, path, found, files))
    return manifest_problems, problems, len(rows)


# ---------------------------------------------------------------------------------------------------
# freshness


def check_freshness(root: Path, base: str | None) -> tuple[list[str], str]:
    """(problems, note). Skips, never fails, without a REF, without git or when REF cannot be resolved."""
    if not base:
        return [], "freshness skipped: no --base"
    if not _is_git_root(root):
        return [], "freshness skipped: not a git checkout"
    resolved = _git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    if resolved is None or resolved.returncode != 0:
        return [], f"freshness skipped: cannot resolve {base}"
    merge_base = _git(root, "merge-base", base, "HEAD")
    start = merge_base.stdout.strip() if merge_base and merge_base.returncode == 0 else base
    diff = _git(root, "diff", "--name-only", "-z", start)
    untracked = _git(root, "ls-files", "-z", "--others", "--exclude-standard")
    if diff is None or diff.returncode != 0 or untracked is None:
        return [], "freshness skipped: git diff failed"
    changed = sorted({n for n in (diff.stdout + untracked.stdout).split("\0") if n})
    touched = [f for f in changed if f.startswith(FRESHNESS_TRIGGERS)]
    if not touched or CHANGELOG in changed:
        return [], f"freshness ok vs {base}"
    log = _git(root, "log", "--format=%B", f"{start}..HEAD")
    text = (log.stdout if log and log.returncode == 0 else "") + os.environ.get(PR_BODY_ENV, "")
    if SKIP_MARKER in text:
        return [], f"freshness skipped by {SKIP_MARKER} marker"
    sample = ", ".join(touched[:3]) + (", ..." if len(touched) > 3 else "")
    return [
        f"{len(touched)} file(s) under server/, compose/ or client/src/ changed vs {base} ({sample}) "
        f"but {CHANGELOG} did not; add an entry, or put {SKIP_MARKER} in a commit message or the PR description"
    ], ""


# ---------------------------------------------------------------------------------------------------
# inspect / search / update / regenerate

# Schema constraints for `update`, kept in sync with manifest.schema.json by hand (stdlib only, no
# jsonschema dependency here either; `check` re-validates the written file against the real schema).
KINDS = ("decision", "handoff", "ledger", "ownership", "changelog", "plan", "agent-rules", "state")
OWNER_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
UPDATABLE_FIELDS = ("kind", "required", "removable", "owner", "update_when", "validate")


def _load_raw_manifest(root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """The manifest as a raw dict (for writing back), or why it can't be read."""
    path = root / MANIFEST
    if not path.is_file():
        return None, [f"{MANIFEST} is missing"]
    try:
        return json.loads(path.read_text(encoding="utf-8")), []
    except (OSError, ValueError) as exc:
        return None, [f"{MANIFEST} is not valid JSON: {exc}"]


def _write_manifest(root: Path, manifest: dict[str, Any]) -> None:
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    (root / MANIFEST).write_text(text, encoding="utf-8")


def cmd_inspect(root: Path, path: str) -> int:
    """Everything known about one artifact: its manifest row, whether it currently exists, whether its
    validator passes right now. One command instead of reading manifest.json and re-deriving this."""
    rows, problems = load_manifest(root)
    if problems:
        print("FAIL inspect refused: the manifest is not usable")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    row = next((r for r in rows if r["path"] == path), None)
    if row is None:
        print(f"no manifest row for path {path!r} (exact match on the manifest's own `path` field;")
        print(f"try `search {path}` for a fuzzy match)")
        return 1
    files = repo_files(root)
    found = match_files(path, files)
    print(json.dumps(row, indent=2, ensure_ascii=False))
    print(f"matches on disk: {len(found)} file(s)" + (f" (e.g. {found[0]})" if found else ""))
    if not found:
        print("validator: n/a, nothing to check" if row["removable"] else "validator: FAIL, missing")
        return 0 if row["removable"] else 1
    issues = VALIDATORS[row["validate"]](root, path, found, files)
    print("validator: ok" if not issues else "validator: FAIL\n  - " + "\n  - ".join(issues))
    return 0 if not issues else 1


def cmd_search(root: Path, term: str) -> int:
    """Every row whose path, kind, owner, update_when or validate mentions `term` (case-insensitive).
    For a 24-row manifest this is what `grep`/`jq` would do; kept as a verb so the schema's own fields
    (not raw JSON punctuation) are what gets matched and printed."""
    rows, problems = load_manifest(root)
    if problems:
        print("FAIL search refused: the manifest is not usable")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    needle = term.lower()
    hits = [
        row
        for row in rows
        if needle in row["path"].lower()
        or needle in row["kind"].lower()
        or needle in row["owner"].lower()
        or needle in row["update_when"].lower()
        or needle in row["validate"].lower()
    ]
    if not hits:
        print(f"no rows match {term!r}")
        return 0
    for row in hits:
        flags = ("required" if row["required"] else "optional") + (
            ", removable" if row["removable"] else ""
        )
        print(f"{row['path']}  [{row['kind']}, {flags}, owner {row['owner']}, {row['validate']}]")
    print(f"{len(hits)} of {len(rows)} row(s)")
    return 0


def cmd_update(root: Path, path: str, field: str, value: str) -> int:
    """Change one field of one row and write the manifest back. Refuses a value `check` would then
    reject (bad enum, bad owner slug, wrong type), and refuses to touch a core artifact's identity in
    a way load_manifest's own invariant forbids (see CORE_ARTIFACTS)."""
    manifest, problems = _load_raw_manifest(root)
    if manifest is None:
        print("FAIL update refused: " + "; ".join(problems))
        return 1
    rows = manifest.get("artifacts", [])
    row = next((r for r in rows if r.get("path") == path), None)
    if row is None:
        print(f"no manifest row for path {path!r}")
        return 1
    if field not in UPDATABLE_FIELDS:
        print(f"FAIL: --field must be one of {', '.join(UPDATABLE_FIELDS)} (path is the key, not editable)")
        return 2
    parsed: Any = value
    if field in ("required", "removable"):
        if value not in ("true", "false"):
            print(f"FAIL: {field} is a boolean; pass true or false")
            return 2
        parsed = value == "true"
    elif field == "kind" and value not in KINDS:
        print(f"FAIL: kind must be one of {', '.join(KINDS)}")
        return 2
    elif field == "validate" and value not in VALIDATORS:
        print(f"FAIL: validate must be one of {', '.join(VALIDATORS)}")
        return 2
    elif field == "owner" and not OWNER_PATTERN.match(value):
        print("FAIL: owner must be a role slug: lowercase, starting with a letter (e.g. backend-lead)")
        return 2
    elif field == "update_when" and not (10 <= len(value) <= 200):
        print("FAIL: update_when must be 10-200 characters")
        return 2
    before = row.get(field)
    row[field] = parsed
    core_kind = CORE_ARTIFACTS.get(path)
    if core_kind is not None and (
        (field == "kind" and parsed != core_kind)
        or (field == "required" and parsed is not True)
        or (field == "removable" and parsed is not False)
    ):
        print(f"FAIL: {path} is a core artifact (kind {core_kind}, required, not removable); refusing")
        return 1
    _write_manifest(root, manifest)
    reloaded, reload_problems = load_manifest(root)
    if reload_problems:
        row[field] = before
        _write_manifest(root, manifest)
        print("FAIL update would break the manifest, rolled back:")
        for problem in reload_problems:
            print(f"  - {problem}")
        return 1
    print(f"{path}: {field} {before!r} -> {parsed!r}")
    return 0


def cmd_regenerate(root: Path) -> int:
    """Rewrite manifest.json with canonical formatting (sorted by path, 2-space indent, trailing
    newline), changing no value. Idempotent: run again and nothing changes. Catches hand-edits that
    drifted from the convention (unsorted rows, trailing whitespace, inconsistent indent)."""
    manifest, problems = _load_raw_manifest(root)
    if manifest is None:
        print("FAIL regenerate refused: " + "; ".join(problems))
        return 1
    before = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    manifest["artifacts"] = sorted(manifest.get("artifacts", []), key=lambda r: r["path"])
    after = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    if before == after:
        print("already canonical, no change")
        return 0
    (root / MANIFEST).write_text(after, encoding="utf-8")
    print(f"regenerated {MANIFEST} (re-sorted by path)")
    return 0


def cmd_check(root: Path, base: str | None, allow_missing_removable: bool) -> int:
    manifest_problems, artifact_problems, count = check_artifacts(root, allow_missing_removable)
    freshness_problems, note = check_freshness(root, base)
    groups = [
        ("manifest", manifest_problems, f"{MANIFEST} valid ({count} artifacts)"),
        ("artifacts", artifact_problems, "required artifacts present, validators pass"),
        ("freshness", freshness_problems, note),
    ]
    failed = 0
    for name, problems, ok_text in groups:
        if problems:
            failed += 1
            print(f"FAIL {name}")
            for problem in problems:
                print(f"  - {problem}")
        else:
            print(f"ok   {name}: {ok_text}")
    if failed:
        print(f"\n{failed} engineering metadata check(s) failed", file=sys.stderr)
        return 1
    return 0


# ---------------------------------------------------------------------------------------------------
# strip


def removable_plan(root: Path) -> tuple[dict[str, list[str]], list[str]]:
    rows, problems = load_manifest(root)
    if problems:
        return {}, problems
    files = repo_files(root)
    matched = artifact_files(rows, files)
    problems = removable_overlaps(rows, matched)
    plan = {r["path"]: matched[r["path"]] for r in rows if r["removable"] and matched[r["path"]]}
    return plan, problems


def _prune_empty_dirs(root: Path, start: Path) -> None:
    directory = start.parent
    while directory != root and root in directory.parents:
        try:
            directory.rmdir()
        except OSError:
            return
        directory = directory.parent


def cmd_strip(root: Path, apply: bool) -> int:
    plan, problems = removable_plan(root)
    if problems:
        print("FAIL strip refused: the manifest is not usable")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    total = 0
    for path, found in plan.items():
        print(f"{'remove' if apply else 'would remove'} {path} ({len(found)} file(s))")
        total += len(found)
        if apply:
            for rel in found:
                target = root / rel
                target.unlink()
                _prune_empty_dirs(root, target)
    print(
        f"{'removed' if apply else 'dry run, nothing changed:'} {total} file(s) in {len(plan)} artifact(s)"
    )
    return 0


# ---------------------------------------------------------------------------------------------------
# verify-removable


def _in_scope(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return (
        rel.startswith(SCAN_DIRS)
        or rel in SCAN_NAMES
        or name in SCAN_NAMES
        or name == "Dockerfile"
        or name.endswith(".Dockerfile")
    )


def _needle(pattern: str) -> re.Pattern[str]:
    """Matches a path mention that is not the tail of a longer name (docs/x is not docs/xy)."""
    if has_glob(pattern):
        literal = re.split(r"[*?\[]", pattern, maxsplit=1)[0]
        return (
            re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(literal))
            if literal
            else re.compile(r"(?!)")
        )
    return re.compile(
        r"(?<![A-Za-z0-9_-])" + re.escape(pattern.rstrip("/")) + r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9])"
    )


def find_references(root: Path, files: list[str], removable: dict[str, list[str]]) -> list[str]:
    owned = {f for fs in removable.values() for f in fs}
    needles = [(p, _needle(p)) for p in removable]
    problems: list[str] = []
    for rel in files:
        if rel in owned or rel.startswith("docs/") or not _in_scope(rel):
            continue
        path = root / rel
        if path.is_symlink() or not path.is_file() or path.stat().st_size > SCAN_MAX_BYTES:
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        text = data.decode("utf-8", errors="replace")
        for pattern, regex in needles:
            for match in regex.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                problems.append(f"{rel}:{line}: reads removable artifact {pattern}")
                break
    return problems


def _dockerignore_rules(text: str) -> list[tuple[bool, re.Pattern[str]]]:
    rules: list[tuple[bool, re.Pattern[str]]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        pattern = line.lstrip("!").strip().lstrip("/").rstrip("/")
        if pattern:
            rules.append((negate, _glob_regex(pattern)))
    return rules


def docker_excluded(rel: str, rules: list[tuple[bool, re.Pattern[str]]]) -> bool:
    """Docker semantics: patterns are root-relative, the last match wins, a matched directory excludes its tree."""
    parts = rel.split("/")
    excluded = False
    for negate, regex in rules:
        if any(regex.match("/".join(parts[: i + 1])) for i in range(len(parts))):
            excluded = not negate
    return excluded


def dockerfile_sources(root: Path, files: list[str]) -> list[tuple[str, str]]:
    """(Dockerfile, source) for every COPY/ADD that reads from the build context."""
    found: list[tuple[str, str]] = []
    for rel in files:
        name = rel.rsplit("/", 1)[-1]
        if not (name == "Dockerfile" or name.endswith(".Dockerfile")):
            continue
        text = re.sub(r"\\\r?\n", " ", _read(root, rel))
        for m in re.finditer(r"^\s*(?:COPY|ADD)\s+(.+)$", text, re.M | re.I):
            body = m.group(1).strip()
            if body.startswith("["):
                try:
                    tokens = [str(t) for t in json.loads(body)]
                except ValueError:
                    tokens = body.split()
            else:
                tokens = body.split()
            flags = [t for t in tokens if t.startswith("--")]
            if any(t.startswith("--from") for t in flags):
                continue
            args = [t for t in tokens if not t.startswith("--")]
            found.extend((rel, a.removeprefix("./")) for a in args[:-1])
    return found


def check_docker_inputs(root: Path, files: list[str], removable: dict[str, list[str]]) -> list[str]:
    owned = sorted({f for fs in removable.values() for f in fs})
    if not owned:
        return []
    if ".dockerignore" not in files:
        return [".dockerignore is missing: the build context would include the removable artifacts"]
    rules = _dockerignore_rules(_read(root, ".dockerignore"))
    problems: list[str] = []
    if not docker_excluded("docs/x.md", rules):
        problems.append(".dockerignore no longer excludes docs/")
    sources = dockerfile_sources(root, files)
    for rel in owned:
        if docker_excluded(rel, rules):
            continue
        for dockerfile, src in sources:
            whole = src in (".", "", "*")
            under = rel == src.rstrip("/") or rel.startswith(src.rstrip("/") + "/")
            if whole or under or fnmatch.fnmatchcase(rel, src):
                problems.append(
                    f"{rel}: in the Docker build context and copied by {dockerfile} (COPY {src})"
                )
                break
    return problems


def _snapshot(root: Path, files: list[str]) -> dict[str, str]:
    snap: dict[str, str] = {}
    for rel in files:
        path = root / rel
        if path.is_symlink():
            snap[rel] = "link:" + os.readlink(path)
        elif path.is_file():
            snap[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return snap


def _copy_tree(root: Path, files: list[str], dest: Path) -> None:
    for rel in files:
        src, dst = root / rel, dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_symlink():
            os.symlink(os.readlink(src), dst)
        elif src.is_file():
            shutil.copy2(src, dst)


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)


def _tail(proc: subprocess.CompletedProcess[str], limit: int = 12) -> list[str]:
    return [f"    {ln}" for ln in (proc.stdout + proc.stderr).strip().splitlines()[-limit:]]


def cmd_verify_removable(root: Path) -> int:
    plan, problems = removable_plan(root)
    if problems:
        print("FAIL manifest")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    files = repo_files(root)
    owned = {f for fs in plan.values() for f in fs}
    stages: list[tuple[str, list[str]]] = [
        ("no code outside docs/ reads a removable artifact", find_references(root, files, plan)),
        (
            "Docker build inputs do not include removable artifacts",
            check_docker_inputs(root, files, plan),
        ),
    ]

    tmp = Path(tempfile.mkdtemp(prefix="engmeta-verify-"))
    try:
        _copy_tree(root, files, tmp)
        before = _snapshot(tmp, files)
        script = tmp / SELF
        copy: list[str] = []
        if not script.is_file():
            copy.append(f"{SELF} is missing from the tree")
        else:
            strip = _run(
                [sys.executable, "-I", str(script), "--root", str(tmp), "strip", "--apply"], tmp
            )
            if strip.returncode != 0:
                copy += ["strip --apply failed:", *_tail(strip)]
            after_files = repo_files(tmp)
            expected = sorted(set(files) - owned)
            if after_files != expected:
                gone = sorted(set(expected) - set(after_files))
                extra = sorted(set(after_files) - set(expected))
                copy.append(
                    f"strip changed more or less than the removable set (lost {gone[:3]}, left {extra[:3]})"
                )
            elif _snapshot(tmp, after_files) != {k: before[k] for k in expected}:
                copy.append("strip modified a file it should not have touched")
            chk = _run(
                [
                    sys.executable,
                    "-I",
                    str(script),
                    "--root",
                    str(tmp),
                    "check",
                    "--allow-missing-removable",
                ],
                tmp,
            )
            if chk.returncode != 0:
                copy += [
                    "check --allow-missing-removable failed on the stripped copy:",
                    *_tail(chk),
                ]
            targets = [d for d in ("server/api", "server/workers") if (tmp / d).is_dir()]
            if targets:
                comp = _run([sys.executable, "-m", "compileall", "-q", *targets], tmp)
                if comp.returncode != 0:
                    copy += ["compileall failed on the stripped copy:", *_tail(comp)]
            standards = tmp / "scripts/ci/check_standards.py"
            if standards.is_file() and _git(tmp, "--version") is not None:
                _git(tmp, "init", "-q")
                _git(tmp, "add", "-A")
                std = _run([sys.executable, "-I", str(standards), "--root", str(tmp)], tmp)
                if std.returncode != 0:
                    copy += ["check_standards.py fails on the stripped copy:", *_tail(std)]
        stages.append(("stripped copy: check, compile and repository standards pass", copy))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = 0
    for name, found in stages:
        if found:
            failed += 1
            print(f"FAIL {name}")
            for problem in found:
                print(f"  - {problem}")
        else:
            print(f"ok   {name}")
    if failed:
        print(f"\n{failed} removability check(s) failed", file=sys.stderr)
        return 1
    print(
        f"removable: {len(owned)} file(s) in {len(plan)} artifact(s) can be stripped without touching the product"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="repository root (default: this repo)"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser(
        "check", help="manifest, required artifacts, validators, optional freshness"
    )
    check.add_argument(
        "--base",
        metavar="REF",
        help=f"git ref to diff against; enables the {CHANGELOG} freshness rule",
    )
    check.add_argument(
        "--allow-missing-removable",
        action="store_true",
        help="tolerate removed removable artifacts (after strip)",
    )
    strip = sub.add_parser(
        "strip", help="list (default) or delete (--apply) the removable artifacts"
    )
    strip.add_argument("--apply", action="store_true", help="delete the files")
    sub.add_parser(
        "verify-removable",
        help="prove the removable set can be stripped without touching the product",
    )
    inspect = sub.add_parser("inspect", help="one artifact's row, presence and validator result")
    inspect.add_argument("path", help="exact `path` value from the manifest")
    search = sub.add_parser("search", help="rows whose path/kind/owner/update_when/validate match a term")
    search.add_argument("term", help="case-insensitive substring")
    update = sub.add_parser("update", help="change one field of one row, refusing an invalid value")
    update.add_argument("path", help="exact `path` value from the manifest")
    update.add_argument("--field", required=True, help=f"one of {', '.join(UPDATABLE_FIELDS)}")
    update.add_argument("--value", required=True, help="the new value (true/false for booleans)")
    sub.add_parser("regenerate", help="rewrite manifest.json with canonical formatting, no value changes")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        parser.error(f"--root {root} is not a directory")
    if args.command == "check":
        return cmd_check(root, args.base, args.allow_missing_removable)
    if args.command == "strip":
        return cmd_strip(root, args.apply)
    if args.command == "inspect":
        return cmd_inspect(root, args.path)
    if args.command == "search":
        return cmd_search(root, args.term)
    if args.command == "update":
        return cmd_update(root, args.path, args.field, args.value)
    if args.command == "regenerate":
        return cmd_regenerate(root)
    return cmd_verify_removable(root)


if __name__ == "__main__":
    raise SystemExit(main())
