#!/usr/bin/env python3
"""Repository standards checker: one fast, deterministic, offline gate (stdlib only).

    python3 scripts/ci/check_standards.py            # check the repository this file lives in
    python3 scripts/ci/check_standards.py --root DIR  # check another checkout (used by the unit tests)

Run by `make standards` (part of `make check`), the pre-commit `standards` hook and the CI `lint` job.
Exit 0 = every standard holds; exit 1 = violations are printed, grouped by check.

Checks: required files; CODEOWNERS covers the security perimeter; no tracked junk; file-size cap with an
allowlist; Python/Node/pnpm pin consistency; `make` targets and paths named in README/DEVELOPER_GUIDE and
script paths named in the Makefile, CI workflows and pre-commit exist; ADR integrity; scripts/ root limited
to an allowlist; nothing tracked under .workspace/.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

REQUIRED_FILES = [
    "SECURITY.md",
    "CONTRIBUTING.md",
    ".editorconfig",
    ".github/CODEOWNERS",
    ".github/pull_request_template.md",
    "docs/adr/README.md",
    "docs/engineering/manifest.json",
    "docs/engineering/README.md",
]
ISSUE_TEMPLATE_DIR = ".github/ISSUE_TEMPLATE"

# Representative paths that must each be matched by a CODEOWNERS rule (the security perimeter).
PERIMETER_SAMPLES = [
    "server/api/sbam_api/tenancy/x.py",
    "server/api/sbam_api/identity/x.py",
    "server/api/sbam_api/db/x.py",
    "server/api/sbam_api/core/x.py",
    "server/api/sbam_api/authz/x.py",  # auth* (any directory or file starting with "auth")
    "server/api/sbam_api/migrations/versions/x.py",
    "compose/compose.yaml",
    ".github/workflows/ci.yml",
    "scripts/hosting/x.py",
    "docs/adr/README.md",
    ".claude/settings.json",
    "AGENTS.md",
]
OWNER = re.compile(r"^(@[A-Za-z0-9][A-Za-z0-9-]*(/[A-Za-z0-9._-]+)?|[^@\s]+@[^@\s]+\.[^@\s]+)$")

JUNK = re.compile(
    r"(^|/)__pycache__/|\.py[co]$|\.log$|\.out$|(^|/)\.DS_Store$|\.swp$|\.orig$|\.rej$"
    r"|(^|/)watch\.(sh|out)$"
)
SIZE_CAP = 1024 * 1024
LARGE_ALLOWLIST = "scripts/ci/large-file-allowlist.txt"
SCRIPTS_ROOT_ALLOWLIST = "scripts/ci/scripts-root-allowlist.txt"
DIGEST_ALLOWLIST = "scripts/ci/unpinned-image-allowlist.txt"

ADR_DIR = "docs/adr"
ADR_FILE = re.compile(r"^(\d{4})-[a-z0-9-]+\.md$")

DOC_FILES = ["README.md", "docs/DEVELOPER_GUIDE.md"]
WIRING_FILES_GLOBS = ["Makefile", ".pre-commit-config.yaml", ".github/workflows/*.yml"]


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True
    ).stdout
    return sorted(p for p in out.decode("utf-8").split("\0") if p)


def read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8", errors="replace")


def load_allowlist(root: Path, rel: str, problems: list[str]) -> dict[str, str]:
    """`path  # reason` lines. A missing file is an empty list; an entry without a reason is a problem."""
    path = root / rel
    entries: dict[str, str] = {}
    if not path.exists():
        return entries
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, _, reason = line.partition("#")
        if not reason.strip():
            problems.append(f"{rel}:{number}: allowlist entry needs a reason after '#'")
        entries[name.strip()] = reason.strip()
    return entries


# ---------------------------------------------------------------------------------------------------
# 1. required files


def check_required_files(root: Path, files: list[str]) -> list[str]:
    present = set(files)
    problems = [f"required file missing: {name}" for name in REQUIRED_FILES if name not in present]
    templates = [
        f
        for f in files
        if f.startswith(ISSUE_TEMPLATE_DIR + "/")
        and f.endswith((".yml", ".yaml"))
        and Path(f).name not in ("config.yml", "config.yaml")
    ]
    if not templates:
        problems.append(f"no issue template (*.yml) under {ISSUE_TEMPLATE_DIR}/")
    return problems


# ---------------------------------------------------------------------------------------------------
# 2. CODEOWNERS


def codeowners_regex(pattern: str) -> re.Pattern[str]:
    """gitignore-style CODEOWNERS pattern to a regex over repo-relative paths (no leading slash)."""
    anchored = pattern.startswith("/") or "/" in pattern.rstrip("/")
    directory_only = pattern.endswith("/")
    body = pattern.strip("/")
    out: list[str] = []
    i = 0
    while i < len(body):
        if body.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif body.startswith("/**", i) and i + 3 == len(body):
            out.append("/.*")
            i += 3
        elif body.startswith("**", i):
            out.append(".*")
            i += 2
        elif body[i] == "*":
            out.append("[^/]*")
            i += 1
        elif body[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(body[i]))
            i += 1
    prefix = "^" if anchored else "^(?:.*/)?"
    suffix = "/.*$" if directory_only else "(?:/.*)?$"
    return re.compile(prefix + "".join(out) + suffix)


def parse_codeowners(text: str) -> tuple[list[tuple[re.Pattern[str], list[str]]], list[str]]:
    rules: list[tuple[re.Pattern[str], list[str]]] = []
    problems: list[str] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        pattern, *owners = line.split()
        bad = [o for o in owners if not OWNER.match(o)]
        if not owners:
            problems.append(f"CODEOWNERS:{number}: rule '{pattern}' has no owner")
        for owner in bad:
            problems.append(f"CODEOWNERS:{number}: '{owner}' is not @user, @org/team or an email")
        rules.append((codeowners_regex(pattern), owners))
    return rules, problems


def check_codeowners(root: Path, files: list[str]) -> list[str]:
    if ".github/CODEOWNERS" not in files:
        return []  # reported by the required-files check
    rules, problems = parse_codeowners(read(root, ".github/CODEOWNERS"))
    for sample in PERIMETER_SAMPLES:
        owners: list[str] = []
        for regex, rule_owners in rules:  # the last matching rule wins
            if regex.match(sample):
                owners = rule_owners
        if not owners:
            problems.append(f"CODEOWNERS does not cover the perimeter path {sample}")
    return problems


# ---------------------------------------------------------------------------------------------------
# 3. tracked junk, 4. size cap


def check_junk(root: Path, files: list[str]) -> list[str]:
    problems = []
    for f in files:
        name = f.rsplit("/", 1)[-1]
        env_file = name.startswith(".env") and not name.endswith(".example")
        if JUNK.search(f) or env_file:
            problems.append(f"tracked junk or secret-bearing file: {f}")
    return problems


def check_sizes(root: Path, files: list[str]) -> list[str]:
    problems: list[str] = []
    allow = load_allowlist(root, LARGE_ALLOWLIST, problems)
    tracked = set(files)
    over: set[str] = set()
    for f in files:
        path = root / f
        if path.is_file() and path.stat().st_size > SIZE_CAP:
            over.add(f)
            if f not in allow:
                kib = path.stat().st_size // 1024
                problems.append(f"{f}: {kib} KiB exceeds the 1 MiB cap (add to {LARGE_ALLOWLIST})")
    for entry in sorted(allow):
        if entry not in tracked:
            problems.append(
                f"{LARGE_ALLOWLIST}: '{entry}' is not a tracked file (remove the entry)"
            )
        elif entry not in over:
            problems.append(f"{LARGE_ALLOWLIST}: '{entry}' is under the cap now (remove the entry)")
    return problems


# ---------------------------------------------------------------------------------------------------
# 5. version pins


def major_minor(version: str) -> str:
    parts = re.findall(r"\d+", version)
    return ".".join(parts[:2])


def check_versions(root: Path, files: list[str]) -> list[str]:
    problems: list[str] = []
    present = set(files)

    # Python: server/.python-version == requires-python == CI python-version == Dockerfile python:X.Y
    py: dict[str, set[str]] = {}
    if "server/.python-version" in present:
        py.setdefault(major_minor(read(root, "server/.python-version")), set()).add(
            "server/.python-version"
        )
    for f in files:
        if f.endswith("pyproject.toml") and not f.startswith("spikes/"):
            m = re.search(r'^requires-python\s*=\s*"==?\s*(\d+\.\d+)', read(root, f), re.M)
            if m:
                py.setdefault(m.group(1), set()).add(f)
        elif f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml")):
            for m in re.finditer(r'python-version:\s*"?(\d+\.\d+)', read(root, f)):
                py.setdefault(m.group(1), set()).add(f)
        elif f.endswith("Dockerfile") or f.endswith(".Dockerfile"):
            if f.startswith("spikes/"):
                continue
            for m in re.finditer(r"^FROM\s+(?:--\S+\s+)?python:(\d+\.\d+)", read(root, f), re.M):
                py.setdefault(m.group(1), set()).add(f)
    if len(py) > 1:
        problems.append("Python version pins disagree: " + _describe(py))

    # Node: client/.nvmrc == engines major == Dockerfile node:N == doctor.sh
    node: dict[str, set[str]] = {}
    if "client/.nvmrc" in present:
        node.setdefault(re.findall(r"\d+", read(root, "client/.nvmrc"))[0], set()).add(
            "client/.nvmrc"
        )
    pnpm_pins: dict[str, set[str]] = {}
    if "client/package.json" in present:
        pkg = json.loads(read(root, "client/package.json"))
        engines = pkg.get("engines", {}).get("node", "")
        m = re.search(r"(\d+)", engines)
        if m:
            node.setdefault(m.group(1), set()).add("client/package.json engines")
        pm = re.match(r"pnpm@(\d+\.\d+\.\d+)", pkg.get("packageManager", ""))
        if pm:
            pnpm_pins.setdefault(pm.group(1), set()).add("client/package.json packageManager")
    for f in files:
        if f.startswith("spikes/"):
            continue
        if f.endswith("Dockerfile") or f.endswith(".Dockerfile"):
            for m in re.finditer(r"^FROM\s+(?:--\S+\s+)?node:(\d+)", read(root, f), re.M):
                node.setdefault(m.group(1), set()).add(f)
        elif f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml")):
            text = read(root, f)
            for m in re.finditer(r'node-version:\s*"?(\d+)', text):
                node.setdefault(m.group(1), set()).add(f)
            for m in re.finditer(
                r"pnpm/action-setup@[^\n]*\n?\s*with:\s*\{\s*version:\s*([\d.]+)", text
            ):
                pnpm_pins.setdefault(m.group(1), set()).add(f)
    if "scripts/dev/doctor.sh" in present:
        m = re.search(r'\[ "\$major" = "(\d+)" \]', read(root, "scripts/dev/doctor.sh"))
        if m:
            node.setdefault(m.group(1), set()).add("scripts/dev/doctor.sh")
    if len(node) > 1:
        problems.append("Node major pins disagree: " + _describe(node))
    if len(pnpm_pins) > 1:
        problems.append("pnpm version pins disagree: " + _describe(pnpm_pins))

    # Every literal base image carries a digest, except the explicit allowlist.
    allow = load_allowlist(root, DIGEST_ALLOWLIST, problems)
    stale = set(allow)
    for f in files:
        if f.startswith("spikes/") or not (f.endswith("Dockerfile") or f.endswith(".Dockerfile")):
            continue
        stages: set[str] = set()
        for m in re.finditer(
            r"^FROM\s+(?:--\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", read(root, f), re.M | re.I
        ):
            image, stage = m.group(1), m.group(2)
            if stage:
                stages.add(stage)
            if image in stages or "$" in image or image == "scratch" or "@sha256:" in image:
                continue
            if f in allow:
                stale.discard(f)
            else:
                problems.append(f"{f}: base image '{image}' has no @sha256 digest")
    for f in sorted(stale):
        problems.append(f"{DIGEST_ALLOWLIST}: '{f}' no longer has an unpinned image (remove entry)")
    return problems


def _describe(pins: dict[str, set[str]]) -> str:
    return "; ".join(f"{v} in {', '.join(sorted(where))}" for v, where in sorted(pins.items()))


# ---------------------------------------------------------------------------------------------------
# 6. Makefile targets and paths named in docs / wiring


def makefile_targets(text: str) -> set[str]:
    targets: set[str] = set()
    for line in text.splitlines():
        if line.startswith((".PHONY", "\t", "#")):
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*:(?!=)", line)
        if m:
            targets.add(m.group(1))
    return targets


def _make_mentions(text: str) -> set[str]:
    """`make <target>` inside inline code spans or fenced blocks (prose like 'make sure' is ignored)."""
    chunks = re.findall(r"`([^`\n]+)`", text)
    for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.S):
        chunks.extend(block.splitlines())
    mentioned: set[str] = set()
    for chunk in chunks:
        for m in re.finditer(r"(?:^|[\s$;&|(])make\s+([a-z][a-z0-9_-]*)", chunk):
            mentioned.add(m.group(1))
    return mentioned


def check_docs_references(root: Path, files: list[str]) -> list[str]:
    problems: list[str] = []
    present = set(files)
    if "Makefile" not in present:
        return ["Makefile missing"]
    targets = makefile_targets(read(root, "Makefile"))
    for doc in DOC_FILES:
        if doc not in present:
            continue
        text = read(root, doc)
        for target in sorted(_make_mentions(text) - targets):
            problems.append(f"{doc}: `make {target}` is not a Makefile target")
        base = (root / doc).parent
        for link in sorted(set(re.findall(r"\]\(([^)\s#]+)(?:#[^)]*)?\)", text))):
            if re.match(r"^[a-z][a-z0-9+.-]*:", link):
                continue
            if not (base / link).exists():
                problems.append(f"{doc}: link target does not exist: {link}")
        for path in sorted(set(re.findall(r"`(scripts/[A-Za-z0-9_./-]+)`", text))):
            if not (root / path.rstrip("/.")).exists():
                problems.append(f"{doc}: path does not exist: {path}")
    return problems


def check_wiring_paths(root: Path, files: list[str]) -> list[str]:
    """Every scripts/... path named in the Makefile, CI workflows and pre-commit config exists."""
    problems: list[str] = []
    wiring = [
        f
        for f in files
        if f in ("Makefile", ".pre-commit-config.yaml")
        or (f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml")))
    ]
    for f in wiring:
        for path in sorted(set(re.findall(r"scripts/[A-Za-z0-9_./-]+", read(root, f)))):
            clean = path.rstrip("./")
            if clean in ("scripts", "scripts/") or not clean:
                continue
            if not (root / clean).exists():
                problems.append(f"{f}: references missing path {clean}")
    return problems


# ---------------------------------------------------------------------------------------------------
# 7. ADR integrity


def check_adrs(root: Path, files: list[str], run_coverage: bool = True) -> list[str]:
    problems: list[str] = []
    numbers: dict[int, list[str]] = {}
    for f in files:
        if f.startswith(ADR_DIR + "/") and "/" not in f[len(ADR_DIR) + 1 :]:
            m = ADR_FILE.match(f.rsplit("/", 1)[-1])
            if m:
                numbers.setdefault(int(m.group(1)), []).append(f)
    if not numbers:
        return [f"no ADR files found under {ADR_DIR}/"]
    for number, names in sorted(numbers.items()):
        if len(names) > 1:
            problems.append(f"duplicate ADR number {number:04d}: {', '.join(names)}")
    missing = [n for n in range(1, max(numbers) + 1) if n not in numbers]
    if missing:
        problems.append("ADR numbering has gaps: " + ", ".join(f"{n:04d}" for n in missing))
    readme = read(root, f"{ADR_DIR}/README.md") if f"{ADR_DIR}/README.md" in files else ""
    for names in numbers.values():
        for name in names:
            base = name.rsplit("/", 1)[-1]
            if f"]({base})" not in readme:
                problems.append(f"{name}: not listed in {ADR_DIR}/README.md")
    script = root / ADR_DIR / "check_coverage.py"
    if run_coverage and script.exists():
        result = subprocess.run(
            [sys.executable, "-I", str(script)], capture_output=True, text=True, cwd=root
        )
        if result.returncode != 0:
            detail = (result.stdout + result.stderr).strip().splitlines()
            problems.append(f"{ADR_DIR}/check_coverage.py failed (exit {result.returncode}):")
            problems.extend(f"    {line}" for line in detail[:15])
    return problems


# ---------------------------------------------------------------------------------------------------
# 8. scripts/ root layout, 9. .workspace


def check_scripts_root(root: Path, files: list[str]) -> list[str]:
    problems: list[str] = []
    allow = load_allowlist(root, SCRIPTS_ROOT_ALLOWLIST, problems)
    loose = {f for f in files if f.startswith("scripts/") and f.count("/") == 1}
    for f in sorted(loose - set(allow)):
        problems.append(
            f"{f}: new file directly under scripts/ (use scripts/ci|dev|ops|... or add it to "
            f"{SCRIPTS_ROOT_ALLOWLIST} with a reason)"
        )
    for entry in sorted(set(allow) - loose):
        problems.append(
            f"{SCRIPTS_ROOT_ALLOWLIST}: '{entry}' is no longer at scripts/ root (remove entry)"
        )
    return problems


def check_workspace(root: Path, files: list[str]) -> list[str]:
    return [
        f"tracked file under .workspace/ (local state must never be committed): {f}"
        for f in files
        if f.startswith(".workspace/")
    ]


CHECKS = [
    ("required files", check_required_files),
    ("CODEOWNERS perimeter", check_codeowners),
    ("tracked junk", check_junk),
    ("file size cap", check_sizes),
    ("version pins", check_versions),
    ("docs and Makefile references", check_docs_references),
    ("CI/Makefile/pre-commit script paths", check_wiring_paths),
    ("ADR integrity", check_adrs),
    ("scripts/ root layout", check_scripts_root),
    (".workspace not tracked", check_workspace),
]


def run_checks(root: Path, files: list[str], run_adr_script: bool = True) -> dict[str, list[str]]:
    results: dict[str, list[str]] = {}
    for name, check in CHECKS:
        if check is check_adrs:
            results[name] = check_adrs(root, files, run_adr_script)
        else:
            results[name] = check(root, files)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="repository root (default: this repo)"
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    results = run_checks(root, tracked_files(root))
    failed = 0
    for name, problems in results.items():
        if problems:
            failed += 1
            print(f"FAIL {name}")
            for problem in problems:
                print(f"  - {problem}")
        else:
            print(f"ok   {name}")
    if failed:
        print(f"\n{failed} standards check(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
