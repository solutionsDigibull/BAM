"""#135 the mock upstream answers an unseen `sbam-sow` prompt with a SowDocument that cites the
chunks the prompt sent, so the SOW stage runs end to end under the CI mock (E15.1-T08 E10)."""

import importlib.util
import json
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import ValidationError
from sbam_contracts.sow import SowDocument
from sbam_workers.sow.context import SowContext
from sbam_workers.sow.generate import check_document

REPO = Path(__file__).resolve().parents[3]
BIFROST_DIR = REPO / "compose/bifrost"
FIXTURES = REPO / "server/tests/llm-mock"
DOC_A, DOC_B = uuid.UUID(int=0xA), uuid.UUID(int=0xB)


def load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


srv = load("llm_mock_server_135", REPO / "compose/docker/llm-mock/server.py")


@pytest.fixture
def mock() -> Any:
    return srv.build(FIXTURES, BIFROST_DIR / "aliases.json")


def sow_request(chunks: str) -> dict[str, Any]:
    """The shape `LlmClient.run` sends for the SOW: the schema in the system message, the bundle's
    chunks (headers as `render_chunk` writes them) in a data block of the user message."""
    return {
        "model": "sbam-sow-primary",
        "messages": [
            {"role": "system", "content": "Write the SOW.\n\nJSON Schema:\n{}"},
            {"role": "user", "content": f'<data name="chunks">\n{chunks}\n</data>'},
        ],
        "metadata": {"prompt_id": "sow-generate"},
    }


def answer(mock: Any, body: dict[str, Any]) -> str:
    status, reply = mock.chat(body)
    assert status == 200, reply
    return str(reply["choices"][0]["message"]["content"])


def test_135_sow_is_marked_for_a_generated_answer() -> None:
    specs = json.loads((BIFROST_DIR / "aliases.json").read_text())
    assert [a for a, s in specs.items() if s.get("mock") == "sow"] == ["sbam-sow"]


def test_135_a_two_chunk_prompt_gets_a_sow_that_passes_the_citation_checks(mock: Any) -> None:
    chunks = (
        f"[chunk c1 doc={DOC_A} line=1]\nThe buyer sends an RFQ.\n\n"
        f"[chunk c2 doc={DOC_B} sheet=Parts cell=A1]\nPart ZEBRA-7731, qty 4."
    )
    text = answer(mock, sow_request(chunks))
    doc = SowDocument.model_validate_json(text)
    context = SowContext(
        mode="FULL",
        blocks={"chunks": chunks},  # what was sent: the grounding check reads it (#1300)
        citable={"c1": frozenset({DOC_A}), "c2": frozenset({DOC_B})},
        locations={},
    )
    assert check_document(context)(doc) == ()
    cited = {c["okf_ref_id"] for c in json.loads(text)["overview"]["citations"]}
    assert cited <= {"c1", "c2"}
    assert {"c1", "c2"} <= {
        c["okf_ref_id"]
        for section in json.loads(text).values()
        for part in (section if isinstance(section, list) else [section])
        for c in part["citations"]
    }
    assert answer(mock, sow_request(chunks)) == text  # deterministic


def test_135_a_prompt_without_chunks_fails_the_schema_cleanly(mock: Any) -> None:
    text = answer(mock, sow_request("(no documents)"))
    with pytest.raises(ValidationError) as caught:
        SowDocument.model_validate_json(text)
    assert {e["type"] for e in caught.value.errors()} == {"too_short"}


def test_135_recorded_sow_fixtures_still_replay(mock: Any) -> None:
    status, reply = mock.chat(
        {
            "model": "sbam-sow-primary",
            "messages": [{"role": "user", "content": "sbam-mock-smoke"}],
            "metadata": {"prompt_id": "smoke"},
        }
    )
    assert status == 200
    assert "Alpha Dynamics" in reply["choices"][0]["message"]["content"]
