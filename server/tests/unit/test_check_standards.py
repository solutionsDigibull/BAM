"""scripts/ci/check_standards.py passes on this repository and catches each kind of break."""

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "check_standards", REPO / "scripts/ci/check_standards.py"
)
assert _spec and _spec.loader
std: ModuleType = importlib.util.module_from_spec(_spec)
sys.modules["check_standards"] = std
_spec.loader.exec_module(std)

OWNED = " @org/team\n"
CODEOWNERS = "".join(
    f"{p}{OWNED}"
    for p in [
        "/server/api/sbam_api/tenancy/",
        "/server/api/sbam_api/identity/",
        "/server/api/sbam_api/db/",
        "/server/api/sbam_api/core/",
        "/server/api/sbam_api/**/auth*",
        "/server/api/sbam_api/migrations/",
        "/compose/",
        "/.github/",
        "/scripts/hosting/",
        "/docs/adr/",
        "/.claude/",
        "/AGENTS.md",
    ]
)

GOOD = {
    "SECURITY.md": "s",
    "CONTRIBUTING.md": "c",
    ".editorconfig": "root = true",
    ".github/CODEOWNERS": CODEOWNERS,
    ".github/pull_request_template.md": "p",
    ".github/ISSUE_TEMPLATE/bug.yml": "name: bug",
    ".github/ISSUE_TEMPLATE/config.yml": "blank_issues_enabled: false",
    "docs/adr/README.md": "| [0001](0001-a.md) | A |\n| [0002](0002-b.md) | B |\n",
    "docs/engineering/manifest.json": "{}",
    "docs/engineering/README.md": "r",
    "docs/adr/0001-a.md": "x",
    "docs/adr/0002-b.md": "x",
    "Makefile": ".PHONY: check lint\ncheck: lint\n\ttrue\nlint:\n\ttrue\n",
    "README.md": "Run `make check`, then `make lint`. Please make sure it passes.\n",
    "docs/DEVELOPER_GUIDE.md": "See [readme](../README.md).\n",
    "server/.python-version": "3.12\n",
    "server/pyproject.toml": '[project]\nrequires-python = "==3.12.*"\n',
    "client/.nvmrc": "22\n",
    "client/package.json": '{"engines": {"node": ">=22 <23"}, "packageManager": "pnpm@10.1.2"}',
    "compose/docker/a.Dockerfile": (
        "FROM python:3.12.15-slim@sha256:abc\nFROM node:22.1-alpine@sha256:def\n"
    ),
    ".github/workflows/ci.yml": (
        'python-version: "3.12"\n'
        "      - uses: pnpm/action-setup@abc # v6\n        with: { version: 10.1.2 }\n"
        "      - run: make lint\n"
    ),
    "scripts/ci/large-file-allowlist.txt": "# none\n",
    "scripts/ci/scripts-root-allowlist.txt": "scripts/old.sh  # kept: referenced by a runbook\n",
    "scripts/old.sh": "#!/bin/sh\n",
}


def build(tmp_path: Path, **overrides: str | None) -> tuple[Path, list[str]]:
    """Write GOOD (with overrides; None deletes) and return the root and its file list."""
    tree = {**GOOD}
    for name, content in overrides.items():
        path = name.replace("_DOT_", ".").replace("__", "/")
        if content is None:
            tree.pop(path, None)
        else:
            tree[path] = content
    for rel, content in tree.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return tmp_path, sorted(tree)


def problems(tmp_path: Path, **overrides: str | None) -> dict[str, list[str]]:
    root, files = build(tmp_path, **overrides)
    return {k: v for k, v in std.run_checks(root, files, run_adr_script=False).items() if v}


def test_good_tree_passes(tmp_path: Path) -> None:
    assert problems(tmp_path) == {}


def test_real_repository_passes() -> None:
    if not (REPO / ".git").exists():
        pytest.skip("not a git checkout")
    results = std.run_checks(REPO, std.tracked_files(REPO))
    assert {k: v for k, v in results.items() if v} == {}


def test_missing_required_file_and_issue_template(tmp_path: Path) -> None:
    root, files = build(tmp_path)
    files = [f for f in files if f not in ("SECURITY.md", ".github/ISSUE_TEMPLATE/bug.yml")]
    out = std.check_required_files(root, files)
    assert any("SECURITY.md" in p for p in out)
    assert any("issue template" in p for p in out)


def test_codeowners_gap_and_bad_owner(tmp_path: Path) -> None:
    text = CODEOWNERS.replace("/compose/ @org/team\n", "/compose/ notahandle\n")
    out = problems(tmp_path, **{".github__CODEOWNERS": text})["CODEOWNERS perimeter"]
    assert any("notahandle" in p for p in out)
    narrowed = CODEOWNERS.replace("/server/api/sbam_api/db/", "/server/api/sbam_api/dbx/")
    out = problems(tmp_path / "b", **{".github__CODEOWNERS": narrowed})["CODEOWNERS perimeter"]
    assert any("sbam_api/db/x.py" in p for p in out)


def test_codeowners_last_match_wins_and_globs() -> None:
    rules, bad = std.parse_codeowners("/a/ @x\n/a/b/\n**/auth* @y\n*.md @z\n")
    assert [p for p in bad if "has no owner" in p]  # /a/b/ lost its owner
    matches = [(r.pattern, o) for r, o in rules if r.match("src/authz/x.py")]
    assert matches and matches[0][1] == ["@y"]
    assert not std.codeowners_regex("/docs/adr/").match("docs/adrx/y.md")
    assert std.codeowners_regex("*.md").match("deep/dir/README.md")


@pytest.mark.parametrize(
    "path",
    ["a/__pycache__/x.cpython-312.pyc", "x.pyc", "run.log", "watch.out", ".env", "c/.env.local"],
)
def test_junk_detected(tmp_path: Path, path: str) -> None:
    assert std.check_junk(tmp_path, ["ok.py", path]) == [
        f"tracked junk or secret-bearing file: {path}"
    ]


def test_env_example_is_not_junk(tmp_path: Path) -> None:
    assert std.check_junk(tmp_path, ["compose/.env.example", ".env.example"]) == []


def test_size_cap_with_allowlist_and_stale_entries(tmp_path: Path) -> None:
    root, files = build(tmp_path, big_DOT_bin="x" * (std.SIZE_CAP + 1))
    out = std.check_sizes(root, files)
    assert out and "big.bin" in out[0]
    allow = tmp_path / std.LARGE_ALLOWLIST
    allow.write_text("big.bin  # fixture\ngone.bin  # stale\nSECURITY.md  # small\n")
    out = std.check_sizes(root, files)
    assert any("gone.bin" in p for p in out) and any("SECURITY.md" in p for p in out)
    assert not any("exceeds" in p for p in out)
    allow.write_text("big.bin\n")
    assert any("needs a reason" in p for p in std.check_sizes(root, files))


@pytest.mark.parametrize(
    ("name", "content", "needle"),
    [
        ("server/.python-version", "3.13\n", "Python version pins disagree"),
        ("client/.nvmrc", "20\n", "Node major pins disagree"),
        (
            "client__package.json",
            '{"engines": {"node": ">=22"}, "packageManager": "pnpm@9.0.0"}',
            "pnpm version pins disagree",
        ),
        (
            "compose__docker__a.Dockerfile",
            "FROM python:3.11.1-slim@sha256:abc\n",
            "Python version pins disagree",
        ),
        ("compose__docker__a.Dockerfile", "FROM python:3.12.15-slim\n", "no @sha256 digest"),
    ],
)
def test_version_pin_drift(tmp_path: Path, name: str, content: str, needle: str) -> None:
    out = problems(tmp_path, **{name: content})["version pins"]
    assert any(needle in p for p in out), out


def test_digest_allowlist_and_stage_refs(tmp_path: Path) -> None:
    docker = "FROM python:3.12.15-slim AS base\nFROM base AS dev\nFROM ${X}\nFROM scratch\n"
    out = problems(tmp_path, compose__docker__a_DOT_Dockerfile=None, compose__Dockerfile=docker)
    assert [p for p in out["version pins"] if "python:3.12.15-slim" in p]
    (tmp_path / std.DIGEST_ALLOWLIST).write_text("compose/Dockerfile  # pre-existing\n")
    assert "version pins" not in problems(tmp_path, compose__Dockerfile=docker)


def test_docs_reference_missing_target_link_and_path(tmp_path: Path) -> None:
    out = problems(
        tmp_path,
        **{
            "README.md": "Run `make nope` and\n```\n$ make ghost\n```\n"
            "[x](docs/missing.md) `scripts/none.sh`\n"
        },
    )["docs and Makefile references"]
    joined = "\n".join(out)
    assert "make nope" in joined and "make ghost" in joined
    assert "docs/missing.md" in joined and "scripts/none.sh" in joined


def test_wiring_path_must_exist(tmp_path: Path) -> None:
    wf = GOOD[".github/workflows/ci.yml"] + "      - run: python3 scripts/ci/gone.py\n"
    out = problems(tmp_path, **{".github__workflows__ci.yml": wf})
    assert any("scripts/ci/gone.py" in p for p in out["CI/Makefile/pre-commit script paths"])


def test_adr_gap_duplicate_and_unindexed(tmp_path: Path) -> None:
    out = problems(
        tmp_path,
        docs__adr__0004_DOT_md=None,
        **{"docs__adr__0004-d.md": "x", "docs__adr__0002-dup.md": "x"},
    )["ADR integrity"]
    joined = "\n".join(out)
    assert "gaps: 0003" in joined and "duplicate ADR number 0002" in joined
    assert "0004-d.md: not listed" in joined


def test_adr_coverage_script_failure_is_reported(tmp_path: Path) -> None:
    root, files = build(
        tmp_path, **{"docs__adr__check_coverage.py": "import sys\nprint('boom')\nsys.exit(1)\n"}
    )
    out = std.check_adrs(root, [*files, "docs/adr/check_coverage.py"])
    assert any("check_coverage.py failed" in p for p in out) and any("boom" in p for p in out)


def test_scripts_root_allowlist(tmp_path: Path) -> None:
    out = problems(tmp_path, scripts__new_DOT_sh="#!/bin/sh\n", scripts__old_DOT_sh=None)
    joined = "\n".join(out["scripts/ root layout"])
    assert "scripts/new.sh: new file directly under scripts/" in joined
    assert "scripts/old.sh" in joined and "no longer at scripts/ root" in joined


def test_workspace_must_not_be_tracked(tmp_path: Path) -> None:
    out = problems(tmp_path, **{".workspace__state__token": "x"})
    assert out[".workspace not tracked"]


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if shutil.which("git") is None:
        pytest.skip("git not available")
    import subprocess

    root, _ = build(tmp_path, **{"SECURITY.md": None})
    subprocess.run(["git", "init", "-q", str(root)], check=True)  # noqa: S603, S607
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)  # noqa: S603, S607
    assert std.main(["--root", str(root)]) == 1
    assert "FAIL" in capsys.readouterr().out
