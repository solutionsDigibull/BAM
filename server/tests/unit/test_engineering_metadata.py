"""scripts/ci/engineering_metadata.py: manifest, required artifacts, freshness, strip, removable."""

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts/ci/engineering_metadata.py"
_spec = importlib.util.spec_from_file_location("engineering_metadata", SCRIPT)
assert _spec and _spec.loader
em: ModuleType = importlib.util.module_from_spec(_spec)
sys.modules["engineering_metadata"] = em
_spec.loader.exec_module(em)

OWNER = "@org/team"
REMOVABLE_DOC = "docs/synthetic-removable.md"
REMOVABLE_DIR = "docs/synthetic-removable-dir"
KEPT_DOC = "docs/synthetic-kept.md"
CORE_FILES = {
    "AGENTS.md": "rules\n",
    "CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n- first entry\n",
    ".github/CODEOWNERS": f"/docs/engineering/ {OWNER}\n/AGENTS.md {OWNER}\n",
    "docs/adr/README.md": "| [0001](0001-a.md) | A |\n",
    "docs/adr/0001-a.md": "x\n",
    "docs/engineering/README.md": "readme\n",
    ".dockerignore": "docs/\n.git\n",
    REMOVABLE_DOC: "removable\n",
    f"{REMOVABLE_DIR}/a.md": "a\n",
    f"{REMOVABLE_DIR}/b.md": "b\n",
    KEPT_DOC: "kept\n",
    "server/api/app.py": "VALUE = 1\n",
}


def row(path: str, kind: str, validate: str, *, required: bool, removable: bool) -> dict[str, Any]:
    return {
        "path": path,
        "kind": kind,
        "required": required,
        "removable": removable,
        "owner": "engineering-lead",
        "update_when": "whenever the artifact changes in a PR",
        "validate": validate,
    }


def good_manifest() -> dict[str, Any]:
    rows = [
        row("AGENTS.md", "agent-rules", "nonempty", required=True, removable=False),
        row("CHANGELOG.md", "changelog", "changelog-format", required=True, removable=False),
        row(".github/CODEOWNERS", "ownership", "codeowners", required=True, removable=False),
        row("docs/adr", "decision", "adr-index", required=True, removable=False),
        row("docs/engineering/README.md", "agent-rules", "exists", required=True, removable=False),
        row(em.MANIFEST, "state", "exists", required=True, removable=False),
        row(em.SCHEMA, "state", "exists", required=True, removable=False),
        row(em.SELF, "state", "exists", required=True, removable=False),
        row(REMOVABLE_DOC, "ledger", "nonempty", required=False, removable=True),
        row(REMOVABLE_DIR, "handoff", "nonempty", required=True, removable=True),
        row(KEPT_DOC, "plan", "nonempty", required=True, removable=False),
    ]
    return {"schema_version": 1, "artifacts": rows}


def build(root: Path, manifest: dict[str, Any] | str | None = None) -> Path:
    """A synthetic tree that passes every check; `manifest` overrides the manifest (str: raw)."""
    files = dict(CORE_FILES)
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for name in (em.SCHEMA, em.SELF):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, target)
    body = good_manifest() if manifest is None else manifest
    text = body if isinstance(body, str) else json.dumps(body, indent=2)
    (root / em.MANIFEST).write_text(text, encoding="utf-8")
    return root


def run(root: Path, *args: str) -> int:
    return int(em.main(["--root", str(root), *args]))


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    cmd = ["git", "-C", str(root), *identity, *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout  # noqa: S603


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.parts
    }


# --- check ---------------------------------------------------------------------------------------


def test_valid_manifest_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(build(tmp_path), "check") == 0
    assert "FAIL" not in capsys.readouterr().out


def test_missing_required_artifact_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    (tmp_path / "AGENTS.md").unlink()
    assert run(tmp_path, "check") == 1
    assert "required artifact missing: AGENTS.md" in capsys.readouterr().out


def test_missing_optional_artifact_is_a_stale_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    (tmp_path / REMOVABLE_DOC).unlink()
    assert run(tmp_path, "check") == 1
    assert "stale manifest row" in capsys.readouterr().out
    assert run(tmp_path, "check", "--allow-missing-removable") == 0


def test_missing_required_removable_only_tolerated_with_flag(tmp_path: Path) -> None:
    build(tmp_path)
    shutil.rmtree(tmp_path / REMOVABLE_DIR)
    assert run(tmp_path, "check") == 1
    assert run(tmp_path, "check", "--allow-missing-removable") == 0
    (tmp_path / KEPT_DOC).unlink()  # a non-removable artifact is never tolerated
    assert run(tmp_path, "check", "--allow-missing-removable") == 1


def test_malformed_json_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(build(tmp_path, "{not json"), "check") == 1
    assert "not valid JSON" in capsys.readouterr().out


def test_missing_manifest_fails(tmp_path: Path) -> None:
    build(tmp_path)
    (tmp_path / em.MANIFEST).unlink()
    assert run(tmp_path, "check") == 1
    assert run(tmp_path, "strip", "--apply") == 1  # strip refuses without a usable manifest


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("kind", "memo", "'memo' is not one of"),
        ("owner", "@someone", "does not match"),
        ("validate", "magic", "is not one of"),
        ("removable", "yes", "expected boolean"),
        ("update_when", "soon", "shorter than"),
        ("path", "/etc/passwd", "repo-relative"),
        ("nope", 1, "unknown field 'nope'"),
    ],
)
def test_malformed_row_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str, value: object, message: str
) -> None:
    manifest = good_manifest()
    manifest["artifacts"][-1][field] = value
    assert run(build(tmp_path, manifest), "check") == 1
    assert message in capsys.readouterr().out


def test_missing_field_and_wrong_version_fail(tmp_path: Path) -> None:
    manifest = good_manifest()
    del manifest["artifacts"][0]["owner"]
    assert run(build(tmp_path / "a", manifest), "check") == 1
    manifest = good_manifest()
    manifest["schema_version"] = 2
    assert run(build(tmp_path / "b", manifest), "check") == 1


def test_core_row_cannot_be_dropped_or_made_removable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = good_manifest()
    manifest["artifacts"] = [r for r in manifest["artifacts"] if r["path"] != "CHANGELOG.md"]
    assert run(build(tmp_path / "a", manifest), "check") == 1
    assert "core artifact CHANGELOG.md has no row" in capsys.readouterr().out
    manifest = good_manifest()
    manifest["artifacts"][0]["removable"] = True
    assert run(build(tmp_path / "b", manifest), "check") == 1
    assert "AGENTS.md must be kind agent-rules, required, not removable" in capsys.readouterr().out


def test_removable_row_cannot_cover_a_kept_artifact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = good_manifest()
    manifest["artifacts"].append(row("docs/*.md", "plan", "exists", required=False, removable=True))
    assert run(build(tmp_path, manifest), "check") == 1
    assert "belongs to" in capsys.readouterr().out


def test_duplicate_path_fails(tmp_path: Path) -> None:
    manifest = good_manifest()
    manifest["artifacts"].append(manifest["artifacts"][0])
    assert run(build(tmp_path, manifest), "check") == 1


def test_validators_catch_bad_content(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    build(tmp_path)
    (tmp_path / "AGENTS.md").write_text("  \n")
    (tmp_path / "CHANGELOG.md").write_text("# Notes\n\n## 2026 stuff\n")
    (tmp_path / ".github/CODEOWNERS").write_text("/server/ notahandle\n/x/\n")
    (tmp_path / "docs/adr/0002-b.md").write_text("x\n")  # not in the index
    out_code = run(tmp_path, "check")
    out = capsys.readouterr().out
    assert out_code == 1
    for needle in (
        "AGENTS.md: file is empty",
        "first heading must be '# Changelog'",
        "is not Unreleased or x.y.z",
        "'notahandle' is not @user",
        "rule '/x/' has no owner",
        "no rule covers docs/engineering/manifest.json",
        "0002-b.md: not listed in docs/adr/README.md",
    ):
        assert needle in out


def test_adr_index_lists_missing_file_and_duplicates(tmp_path: Path) -> None:
    build(tmp_path)
    (tmp_path / "docs/adr/README.md").write_text(
        "| [0001](0001-a.md) | A |\n| [0003](0003-gone.md) | G |\n"
    )
    (tmp_path / "docs/adr/0001-dup.md").write_text("x\n")
    files = em.repo_files(tmp_path)
    found = em.v_adr_index(tmp_path, "docs/adr", em.match_files("docs/adr", files), files)
    assert any("duplicate ADR number 0001" in p for p in found)
    assert any("0003-gone.md, which does not exist" in p for p in found)
    assert any("0001-dup.md: not listed" in p for p in found)


def test_glob_and_directory_matching() -> None:
    files = ["a/x.md", "a/b/y.md", "a/b/z.txt", "ab/q.md", "top.md"]
    assert em.match_files("a", files) == ["a/x.md", "a/b/y.md", "a/b/z.txt"]
    assert em.match_files("a/*.md", files) == ["a/x.md"]
    assert em.match_files("a/**/*.md", files) == ["a/x.md", "a/b/y.md"]  # ** may be zero dirs
    assert em.match_files("a/*", files) == ["a/x.md", "a/b/y.md", "a/b/z.txt"]
    assert em.match_files("top.md", files) == ["top.md"]


# --- freshness -----------------------------------------------------------------------------------


def git_repo(root: Path) -> str:
    """A committed synthetic repo; returns the base commit."""
    build(root)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return git(root, "rev-parse", "HEAD").strip()


def test_freshness_fails_when_server_changes_without_changelog(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git_repo(tmp_path)
    (tmp_path / "server/api/app.py").write_text("VALUE = 2\n")
    git(tmp_path, "commit", "-qam", "change server")
    assert run(tmp_path, "check", "--base", base) == 1
    assert "CHANGELOG.md did not" in capsys.readouterr().out


@pytest.mark.parametrize("path", ["compose/compose.yaml", "client/src/page.tsx"])
def test_freshness_triggers_on_compose_and_client_src(tmp_path: Path, path: str) -> None:
    base = git_repo(tmp_path)
    (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / path).write_text("x\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "change")
    assert run(tmp_path, "check", "--base", base) == 1


def test_freshness_passes_with_changelog_change(tmp_path: Path) -> None:
    base = git_repo(tmp_path)
    (tmp_path / "server/api/app.py").write_text("VALUE = 2\n")
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n\n- first\n- second\n")
    git(tmp_path, "commit", "-qam", "change server and changelog")
    assert run(tmp_path, "check", "--base", base) == 0


def test_freshness_ignores_docs_only_changes(tmp_path: Path) -> None:
    base = git_repo(tmp_path)
    (tmp_path / KEPT_DOC).write_text("changed\n")
    git(tmp_path, "commit", "-qam", "docs only")
    assert run(tmp_path, "check", "--base", base) == 0


def test_freshness_skip_marker_in_commit_message(tmp_path: Path) -> None:
    base = git_repo(tmp_path)
    (tmp_path / "server/api/app.py").write_text("VALUE = 2\n")
    git(tmp_path, "commit", "-qam", "refactor\n\nno behaviour change [skip-changelog]")
    assert run(tmp_path, "check", "--base", base) == 0


def test_freshness_skip_marker_in_pr_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = git_repo(tmp_path)
    (tmp_path / "server/api/app.py").write_text("VALUE = 2\n")
    git(tmp_path, "commit", "-qam", "change")
    assert run(tmp_path, "check", "--base", base) == 1
    monkeypatch.setenv("METADATA_PR_BODY", "test-only change [skip-changelog]")
    assert run(tmp_path, "check", "--base", base) == 0


def test_freshness_counts_uncommitted_and_untracked_changes(tmp_path: Path) -> None:
    base = git_repo(tmp_path)
    (tmp_path / "server/api/new.py").write_text("X = 1\n")  # untracked
    assert run(tmp_path, "check", "--base", base) == 1


def test_freshness_skipped_without_ref_git_or_resolvable_ref(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git_repo(tmp_path / "repo")
    (tmp_path / "repo/server/api/app.py").write_text("VALUE = 2\n")
    git(tmp_path / "repo", "commit", "-qam", "change")
    assert run(tmp_path / "repo", "check") == 0  # no REF
    assert run(tmp_path / "repo", "check", "--base", "no-such-ref") == 0  # unresolvable
    assert "cannot resolve no-such-ref" in capsys.readouterr().out
    plain = build(tmp_path / "plain")  # no git at all
    assert run(plain, "check", "--base", base) == 0
    assert "not a git checkout" in capsys.readouterr().out


# --- strip ---------------------------------------------------------------------------------------


def test_strip_dry_run_changes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    build(tmp_path)
    before = snapshot(tmp_path)
    assert run(tmp_path, "strip") == 0
    assert snapshot(tmp_path) == before
    out = capsys.readouterr().out
    assert f"would remove {REMOVABLE_DOC}" in out
    assert "dry run" in out


def test_strip_apply_removes_exactly_the_removable_set(tmp_path: Path) -> None:
    build(tmp_path)
    (tmp_path / "docs/untracked-neighbour.md").write_text("not in the manifest\n")
    before = snapshot(tmp_path)
    assert run(tmp_path, "strip", "--apply") == 0
    removed = {REMOVABLE_DOC, f"{REMOVABLE_DIR}/a.md", f"{REMOVABLE_DIR}/b.md"}
    assert set(before) - set(snapshot(tmp_path)) == removed
    assert {k: v for k, v in snapshot(tmp_path).items()} == {
        k: v for k, v in before.items() if k not in removed
    }
    assert not (tmp_path / REMOVABLE_DIR).exists()  # emptied directory is pruned
    assert (tmp_path / "docs").is_dir()
    assert run(tmp_path, "check", "--allow-missing-removable") == 0


def test_strip_is_idempotent(tmp_path: Path) -> None:
    build(tmp_path)
    assert run(tmp_path, "strip", "--apply") == 0
    after_first = snapshot(tmp_path)
    assert run(tmp_path, "strip", "--apply") == 0
    assert snapshot(tmp_path) == after_first


def test_usage_errors_exit_2(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run(tmp_path)  # no subcommand
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        run(tmp_path / "missing", "check")
    assert excinfo.value.code == 2


# --- verify-removable ----------------------------------------------------------------------------


def test_verify_removable_passes_on_a_clean_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    (tmp_path / "server/api/app.py").write_text("print('docs/ is not a removable path')\n")
    assert run(tmp_path, "verify-removable") == 0
    assert "can be stripped without touching the product" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("reader", "content"),
    [
        ("server/api/app.py", f"open('{REMOVABLE_DOC}')\n"),
        ("scripts/tool.sh", f"cat {REMOVABLE_DIR}/a.md\n"),
        (".github/workflows/x.yml", f"run: cat ../{REMOVABLE_DOC}\n"),
        ("Makefile", f"all:\n\tcat {REMOVABLE_DOC}\n"),
    ],
)
def test_verify_removable_fails_when_code_reads_a_removable_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], reader: str, content: str
) -> None:
    line = content.count("\n", 0, content.index("docs/synthetic-removable")) + 1
    build(tmp_path)
    (tmp_path / reader).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / reader).write_text(content)
    assert run(tmp_path, "verify-removable") == 1
    assert f"{reader}:{line}: reads removable artifact" in capsys.readouterr().out


def test_verify_removable_ignores_docs_and_kept_artifacts(tmp_path: Path) -> None:
    build(tmp_path)
    (tmp_path / "docs/other.md").write_text(f"see {REMOVABLE_DOC}\n")  # docs may cross-link
    (tmp_path / "server/api/app.py").write_text(f"read('{KEPT_DOC}')\n")
    assert run(tmp_path, "verify-removable") == 0


def test_verify_removable_a_longer_name_is_not_a_reference(tmp_path: Path) -> None:
    build(tmp_path)
    (tmp_path / "server/api/app.py").write_text(
        f"x = '{REMOVABLE_DOC}.bak'\ny = 'a{REMOVABLE_DOC}'\n"
    )
    assert run(tmp_path, "verify-removable") == 0


def test_verify_removable_fails_when_dockerignore_lets_docs_in(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    (tmp_path / ".dockerignore").write_text(".git\n")
    (tmp_path / "compose/docker").mkdir(parents=True)
    (tmp_path / "compose/docker/a.Dockerfile").write_text("FROM scratch\nCOPY . /src\n")
    assert run(tmp_path, "verify-removable") == 1
    out = capsys.readouterr().out
    assert "no longer excludes docs/" in out
    assert "copied by compose/docker/a.Dockerfile" in out


def test_verify_removable_dockerfile_copying_only_code_is_fine(tmp_path: Path) -> None:
    build(tmp_path)
    (tmp_path / ".dockerignore").write_text("docs/\n!docs/keep.md\n")
    (tmp_path / "compose/docker").mkdir(parents=True)
    (tmp_path / "compose/docker/a.Dockerfile").write_text(
        "FROM scratch\nCOPY server/api /src/api\nCOPY --from=x /y /z\n"
    )
    assert run(tmp_path, "verify-removable") == 0


def test_verify_removable_detects_a_removable_core_flag_flip(tmp_path: Path) -> None:
    manifest = good_manifest()
    manifest["artifacts"][1]["removable"] = True  # CHANGELOG.md
    assert run(build(tmp_path, manifest), "verify-removable") == 1


# --- inspect --------------------------------------------------------------------------------


def test_inspect_prints_row_and_validator_ok(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(build(tmp_path), "inspect", "AGENTS.md") == 0
    out = capsys.readouterr().out
    assert '"path": "AGENTS.md"' in out
    assert "validator: ok" in out


def test_inspect_unknown_path_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    build(tmp_path)
    assert run(tmp_path, "inspect", "nope.md") == 1
    assert "no manifest row for path" in capsys.readouterr().out


def test_inspect_reports_validator_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    (tmp_path / KEPT_DOC).write_text("")  # nonempty validator should now fail
    assert run(tmp_path, "inspect", KEPT_DOC) == 1
    assert "validator: FAIL" in capsys.readouterr().out


def test_inspect_missing_required_file_fails_without_a_validator_crash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    (tmp_path / KEPT_DOC).unlink()
    assert run(tmp_path, "inspect", KEPT_DOC) == 1
    assert "validator: FAIL, missing" in capsys.readouterr().out


def test_inspect_missing_removable_file_is_not_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    (tmp_path / REMOVABLE_DOC).unlink()
    assert run(tmp_path, "inspect", REMOVABLE_DOC) == 0
    assert "n/a, nothing to check" in capsys.readouterr().out


# --- search ------------------------------------------------------------------------------------


def test_search_matches_across_fields_case_insensitive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    assert run(tmp_path, "search", "DECISION") == 0
    out = capsys.readouterr().out
    assert "docs/adr" in out
    assert "1 of 11 row(s)" in out  # good_manifest() has 11 rows


def test_search_no_match_is_not_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path)
    assert run(tmp_path, "search", "no-such-term") == 0
    assert "no rows match" in capsys.readouterr().out


# --- update ------------------------------------------------------------------------------------


def test_update_changes_a_field_and_persists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path)
    assert run(root, "update", KEPT_DOC, "--field", "owner", "--value", "product-owner") == 0
    assert "owner 'engineering-lead' -> 'product-owner'" in capsys.readouterr().out
    manifest = json.loads((root / em.MANIFEST).read_text())
    row_ = next(r for r in manifest["artifacts"] if r["path"] == KEPT_DOC)
    assert row_["owner"] == "product-owner"
    assert run(root, "check") == 0  # still a valid manifest afterward


def test_update_unknown_path_fails(tmp_path: Path) -> None:
    assert run(build(tmp_path), "update", "nope.md", "--field", "owner", "--value", "x") == 1


def test_update_rejects_bad_field_name(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = build(tmp_path)
    assert run(root, "update", KEPT_DOC, "--field", "path", "--value", "x") == 2
    assert "must be one of" in capsys.readouterr().out


def test_update_rejects_bad_enum_value(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "update", KEPT_DOC, "--field", "kind", "--value", "nope") == 2
    assert run(root, "update", KEPT_DOC, "--field", "validate", "--value", "nope") == 2


def test_update_rejects_bad_owner_slug(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "update", KEPT_DOC, "--field", "owner", "--value", "Not-A-Slug") == 2


def test_update_rejects_short_update_when(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "update", KEPT_DOC, "--field", "update_when", "--value", "short") == 2


def test_update_rejects_bad_boolean(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "update", KEPT_DOC, "--field", "required", "--value", "yes") == 2


def test_update_refuses_to_weaken_a_core_artifact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path)
    assert run(root, "update", "AGENTS.md", "--field", "required", "--value", "false") == 1
    assert "core artifact" in capsys.readouterr().out
    manifest = json.loads((root / em.MANIFEST).read_text())
    row_ = next(r for r in manifest["artifacts"] if r["path"] == "AGENTS.md")
    assert row_["required"] is True  # untouched


def test_update_refuses_to_make_a_core_artifact_removable(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "update", "AGENTS.md", "--field", "removable", "--value", "true") == 1


# --- regenerate ----------------------------------------------------------------------------------


def test_regenerate_sorts_without_changing_values(tmp_path: Path) -> None:
    manifest = good_manifest()
    manifest["artifacts"].reverse()
    root = build(tmp_path, manifest)
    before = {r["path"]: r for r in manifest["artifacts"]}
    assert run(root, "regenerate") == 0
    after = json.loads((root / em.MANIFEST).read_text())["artifacts"]
    assert [r["path"] for r in after] == sorted(before)
    assert {r["path"]: r for r in after} == before  # same rows, only order changed
    assert run(root, "check") == 0


def test_regenerate_is_idempotent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = build(tmp_path)
    run(root, "regenerate")
    capsys.readouterr()
    assert run(root, "regenerate") == 0
    assert "already canonical" in capsys.readouterr().out


def test_regenerate_refuses_a_broken_manifest(tmp_path: Path) -> None:
    root = build(tmp_path, "not json")
    assert run(root, "regenerate") == 1


# --- the real repository -------------------------------------------------------------------------


def test_real_repository_check_passes(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(REPO, "check") == 0, capsys.readouterr().out


def test_real_repository_verify_removable_passes(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(REPO, "verify-removable") == 0, capsys.readouterr().out


def test_real_manifest_rows_are_unique_and_exist() -> None:
    manifest = json.loads((REPO / em.MANIFEST).read_text())
    paths = [r["path"] for r in manifest["artifacts"]]
    assert len(paths) == len(set(paths))
    files = em.repo_files(REPO)
    assert all(em.match_files(p, files) for p in paths)
