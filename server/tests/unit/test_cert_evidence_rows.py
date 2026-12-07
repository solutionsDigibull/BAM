"""The manifest stage records the passing contract and schema evidence the certifier requires.

`certify.checklist.REQUIRED_GATES` lists ISATVON_CONTRACT and SCHEMA_SQL, read by the build's stage
key. Nothing wrote a passing row for either, so no build could certify. `passing_gate_rows` is
what the manifest stage's `save` now records.
"""

import uuid
from types import SimpleNamespace
from typing import Any

from sbam_workers.build.manifest import CONTRACT_TOOL, SCHEMA_TOOL, passing_gate_rows

HASH = "ab" * 32


def inp() -> Any:
    return SimpleNamespace(sub_skill_id=uuid.uuid4(), build_no=2, cycle=1, attempt=0)


def gates(rows: list[dict[str, Any]]) -> list[str]:
    return [r["gate"] for r in rows]


def test_cert_ev_t01_a_matching_passed_schema_gives_both_rows() -> None:
    rows = passing_gate_rows(inp(), HASH, HASH)
    assert gates(rows) == ["ISATVON_CONTRACT", "SCHEMA_SQL"]


def test_cert_ev_t02_the_sha256_prefix_does_not_change_the_comparison() -> None:
    assert gates(passing_gate_rows(inp(), "sha256:" + HASH, HASH)) == [
        "ISATVON_CONTRACT",
        "SCHEMA_SQL",
    ]
    assert gates(passing_gate_rows(inp(), HASH, "sha256:" + HASH)) == [
        "ISATVON_CONTRACT",
        "SCHEMA_SQL",
    ]


def test_cert_ev_t03_no_passed_schema_means_no_schema_row() -> None:
    assert gates(passing_gate_rows(inp(), HASH, None)) == ["ISATVON_CONTRACT"]
    assert gates(passing_gate_rows(inp(), HASH, "")) == ["ISATVON_CONTRACT"]


def test_cert_ev_t04_another_schema_hash_means_no_schema_row() -> None:
    assert gates(passing_gate_rows(inp(), HASH, "cd" * 32)) == ["ISATVON_CONTRACT"]


def test_cert_ev_t05_every_row_is_passed_with_the_stage_key_and_no_findings() -> None:
    given = inp()
    for row in passing_gate_rows(given, HASH, HASH):
        assert row["status"] == "PASSED" and row["findings"] == []
        assert row["sub_skill_id"] == given.sub_skill_id
        assert (row["build_no"], row["cycle"], row["attempt"]) == (2, 1, 0)
        assert row["created_by"] == "SYSTEM"
        assert "code_attempt_id" not in row  # a stage that runs before the attempt names none


def test_cert_ev_t06_each_row_names_the_check_that_really_ran() -> None:
    contract, schema = passing_gate_rows(inp(), HASH, HASH)
    assert contract["tool_version"] == CONTRACT_TOOL
    assert schema["tool_version"] == f"{SCHEMA_TOOL}, schema {HASH[:12]}"
    assert max(len(r["tool_version"]) for r in (contract, schema)) <= 80  # the column's width
