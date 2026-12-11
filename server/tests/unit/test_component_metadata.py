"""scripts/ci/component_metadata.py: check, search, show, update, regenerate, remove."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts/ci/component_metadata.py"
_spec = importlib.util.spec_from_file_location("component_metadata", SCRIPT)
assert _spec and _spec.loader
cm: ModuleType = importlib.util.module_from_spec(_spec)
sys.modules["component_metadata"] = cm
_spec.loader.exec_module(cm)


def component(path: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "path": path,
        "purpose": "A test component, long enough.",
        "owner": "d1",
    }
    body.update(overrides)
    return body


def build(root: Path, components: list[dict[str, Any]] | None = None) -> Path:
    """A synthetic tree: the schema (copied from the real repo) plus a components.json whose
    `path`s exist as empty files under `root`."""
    schema_target = root / cm.SCHEMA
    schema_target.parent.mkdir(parents=True, exist_ok=True)
    schema_target.write_text((REPO / cm.SCHEMA).read_text(encoding="utf-8"), encoding="utf-8")
    rows = [component("server/a.py")] if components is None else components
    for row in rows:
        target = root / row["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_text("", encoding="utf-8")
    body = {"schema_version": 1, "components": rows}
    (root / cm.COMPONENTS).write_text(json.dumps(body, indent=2), encoding="utf-8")
    return root


def run(root: Path, *args: str) -> int:
    return int(cm.main(["--root", str(root), *args]))


def read(root: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((root / cm.COMPONENTS).read_text(encoding="utf-8"))
    return data


def test_valid_file_passes(tmp_path: Path) -> None:
    assert run(build(tmp_path), "check") == 0


def test_missing_path_fails(tmp_path: Path) -> None:
    root = build(tmp_path)
    (root / "server/a.py").unlink()
    assert run(root, "check") == 1


def test_unresolved_dependency_fails(tmp_path: Path) -> None:
    root = build(tmp_path, [component("server/a.py", dependencies=["server/missing.py"])])
    assert run(root, "check") == 1


def test_duplicate_path_fails(tmp_path: Path) -> None:
    rows = [component("server/a.py"), component("server/a.py", owner="d2")]
    root = build(tmp_path, rows)
    assert run(root, "check") == 1


def test_malformed_json_fails(tmp_path: Path) -> None:
    root = build(tmp_path)
    (root / cm.COMPONENTS).write_text("{not json", encoding="utf-8")
    assert run(root, "check") == 1


def test_missing_components_file_fails(tmp_path: Path) -> None:
    root = build(tmp_path)
    (root / cm.COMPONENTS).unlink()
    assert run(root, "check") == 1


def test_search_matches_purpose_path_and_unfinished_work(tmp_path: Path, capsys: Any) -> None:
    rows = [
        component("server/a.py", purpose="Handles the widget pipeline end to end."),
        component("server/b.py", unfinished_work=["migrate the gadget queue later"]),
    ]
    root = build(tmp_path, rows)
    assert run(root, "search", "widget") == 0
    assert "server/a.py" in capsys.readouterr().out
    assert run(root, "search", "gadget") == 0
    assert "server/b.py" in capsys.readouterr().out
    assert run(root, "search", "nothing-matches-this") == 1


def test_show_prints_the_record(tmp_path: Path, capsys: Any) -> None:
    root = build(tmp_path, [component("server/a.py", purpose="A very specific purpose text.")])
    assert run(root, "show", "server/a.py") == 0
    assert "A very specific purpose text." in capsys.readouterr().out
    assert run(root, "show", "server/missing.py") == 1


def test_update_requires_purpose_and_owner_for_a_new_component(tmp_path: Path) -> None:
    root = build(tmp_path)
    (root / "server/new.py").write_text("", encoding="utf-8")
    assert run(root, "update", "server/new.py", "--purpose", "a long enough purpose") == 2


def test_update_creates_a_new_component(tmp_path: Path) -> None:
    root = build(tmp_path)
    (root / "server/new.py").write_text("", encoding="utf-8")
    assert (
        run(
            root,
            "update",
            "server/new.py",
            "--purpose",
            "A brand new tracked component.",
            "--owner",
            "d2",
        )
        == 0
    )
    data = read(root)
    assert any(c["path"] == "server/new.py" and c["owner"] == "d2" for c in data["components"])


def test_update_appends_decisions_and_unfinished_work(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert (
        run(root, "update", "server/a.py", "--add-decision", "did a thing", "--session", "s1") == 0
    )
    assert run(root, "update", "server/a.py", "--add-unfinished", "do another thing") == 0
    found = next(c for c in read(root)["components"] if c["path"] == "server/a.py")
    decision = found["decisions"][-1]
    assert decision == {"date": decision["date"], "text": "did a thing", "session": "s1"}
    assert found["unfinished_work"] == ["do another thing"]


def test_update_removes_one_unfinished_work_entry(tmp_path: Path) -> None:
    root = build(tmp_path, [component("server/a.py", unfinished_work=["keep this", "drop this"])])
    assert run(root, "update", "server/a.py", "--remove-unfinished", "drop this") == 0
    found = next(c for c in read(root)["components"] if c["path"] == "server/a.py")
    assert found["unfinished_work"] == ["keep this"]


def test_update_rejects_a_change_that_breaks_the_schema(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "update", "server/a.py", "--owner", "not a valid slug!!") == 1
    found = next(c for c in read(root)["components"] if c["path"] == "server/a.py")
    assert found["owner"] == "d1"  # unchanged


def test_regenerate_stamps_commit_and_date(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "regenerate", "server/a.py", "--commit", "deadbee") == 0
    found = next(c for c in read(root)["components"] if c["path"] == "server/a.py")
    assert found["last_verified_commit"] == "deadbee"
    assert found["last_verified_date"]  # stamped to today, format checked by the schema


def test_regenerate_an_unknown_component_fails(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "regenerate", "server/missing.py", "--commit", "deadbee") == 1


def test_remove_deletes_the_record(tmp_path: Path) -> None:
    root = build(tmp_path, [component("server/a.py"), component("server/b.py")])
    (root / "server/b.py").write_text("", encoding="utf-8")
    assert run(root, "remove", "server/a.py") == 0
    data = read(root)
    assert [c["path"] for c in data["components"]] == ["server/b.py"]


def test_remove_an_unknown_component_fails(tmp_path: Path) -> None:
    root = build(tmp_path)
    assert run(root, "remove", "server/missing.py") == 1
