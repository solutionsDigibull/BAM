"""AGENT_PACK: the pack in `compose/agent-runner/pack` is sent to the sidecar as `in/pack/`."""

import re
from pathlib import Path

import pytest
from codegen_cases import ms01_params
from sbam_workers.build import agent_stage

REPO = Path(__file__).resolve().parents[3]
PACK = REPO / "compose/agent-runner/pack"
IN_NAME = re.compile(
    r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$"
)  # the sidecar's (compose/agent-runner/server.py)


def test_pack_is_off_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(agent_stage.PACK_ENV, raising=False)
    assert agent_stage.pack_files() == {}
    assert not any(k.startswith("pack/") for k in agent_stage.contract_files(ms01_params()))


def test_shipped_pack_is_sent_as_in_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(agent_stage.PACK_ENV, str(PACK))
    files = agent_stage.contract_files(ms01_params())
    sent = {k for k in files if k.startswith("pack/")}
    assert {"pack/rules/common.md", "pack/rules/python-code.md", "pack/rules/sql.md"} <= sent
    assert len([k for k in sent if k.startswith("pack/reference/")]) == 4
    assert all(IN_NAME.fullmatch(k) for k in sent)
    assert (
        "manifest.json" in files and "schema.sql" in files
    )  # the pack adds to the contract, never replaces it


def test_only_regular_markdown_inside_the_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules/a.md").write_text("a", encoding="utf-8")
    (tmp_path / "rules/skip.txt").write_text("no", encoding="utf-8")
    secret = tmp_path.parent / f"{tmp_path.name}-secret.md"
    secret.write_text("outside", encoding="utf-8")
    (tmp_path / "rules/link.md").symlink_to(secret)
    monkeypatch.setenv(agent_stage.PACK_ENV, str(tmp_path))
    assert agent_stage.pack_files() == {"pack/rules/a.md": "a"}


def test_a_wrong_path_fails_loudly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(agent_stage.PACK_ENV, str(tmp_path / "missing"))
    with pytest.raises(ValueError, match=agent_stage.PACK_ENV):
        agent_stage.pack_files()


def test_prompt_documents_in_pack() -> None:
    prompt = (REPO / "compose/agent-runner/PROMPT.md").read_text(encoding="utf-8")
    assert "`in/pack/` (when present)" in prompt
    assert {p.name for p in (PACK / "rules").glob("*.md")} == {
        "common.md",
        "python-code.md",
        "sql.md",
    }
