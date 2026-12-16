"""E1.2 contract tests: Pydantic → JSON Schema → TypeScript generation and the drift check.

The TypeScript step needs Node and the client's `json-schema-to-typescript`; without them these
tests skip locally. The CI job "contract drift" always has both.
"""

import json
import re
import shutil
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fixtures import fixture_path
from jsonschema import Draft202012Validator
from pydantic import BaseModel
from sbam_contracts import (
    account_approval,
    admin_licenses,
    admin_settings,
    audit,
    budget,
    build_dashboard,
    build_timeline,
    code_view,
    connections,
    documents,
    email_policy,
    evals,
    exports,
    harness,
    held_patch,
    identity,
    invitations,
    isatvon14,
    isatvon_grid,
    isatvon_macros,
    isatvon_workbench,
    knowledge,
    llm_cache,
    llm_slots,
    llm_usage,
    manifest,
    manifest_api,
    masters,
    masters_api,
    masters_parse,
    masters_scan,
    masters_v03,
    mocks,
    notifications,
    observability,
    okf,
    preflight,
    projects,
    promptfoo,
    repo_catalog,
    repo_choice,
    repo_decision,
    repo_overlay,
    repo_scan,
    request_change,
    review,
    rules_workspace,
    runs,
    runtime_registry,
    sandbox,
    schema_review,
    schema_sql,
    sow,
    sow_api,
    staging,
    state_machines,
    testgen,
    workflow_commit,
    workflow_registry,
    workflow_repos,
    workflow_versions,
)
from sbam_contracts._jsonschema import DRAFT, contract_schema
from sbam_contracts.canonical import sha256_of
from sbam_contracts.gen import (
    REPO,
    SCHEMA_DIR,
    TS_FILE,
    drift,
    generate,
    main,
    ts_bundle,
)
from sbam_contracts.masters_workbook import parse_workbook
from sbam_contracts.registry import ROOTS

TS_GENERATOR = REPO / "client" / "node_modules" / "json-schema-to-typescript"
pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not TS_GENERATOR.exists(),
    reason="needs Node and `pnpm --dir client install` (always present in the CI drift job)",
)
TS_RELATIVE = "client/src/contracts/index.ts"
SOW_SCHEMA = "server/contracts/schemas/sow/sow_document.schema.json"


@pytest.fixture(scope="module")
def generated() -> dict[Path, bytes]:
    return generate()


@pytest.fixture(scope="module")
def ts(generated: dict[Path, bytes]) -> str:
    return generated[TS_FILE].decode("utf-8")


def mirror(files: dict[Path, bytes], root: Path) -> Path:
    """Copy the committed generated files into `root`, at the same relative paths."""
    for path in files:
        target = root / path.relative_to(REPO)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return root


def interface(ts: str, name: str) -> str:
    match = re.search(rf"^export interface {name} \{{\n(.*?)^\}}", ts, re.MULTILINE | re.DOTALL)
    assert match, f"no interface {name} in the generated TypeScript"
    return match.group(1)


def committed_schema(path: str) -> dict[str, Any]:
    data = json.loads((SCHEMA_DIR / f"{path}.schema.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


# --- T01 / T04: clean and deterministic -----------------------------------------------------------


def test_e1_2_t01_generation_matches_the_committed_files(
    generated: dict[Path, bytes],
) -> None:
    assert drift(generated) == [], "run `make contracts` and commit the result"


def test_e1_2_t01_check_command_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--check"]) == 0
    assert "contracts up to date" in capsys.readouterr().out


def test_e1_2_t04_generation_is_byte_identical(generated: dict[Path, bytes]) -> None:
    assert generate() == generated


def test_e1_2_generated_files_use_lf_only(generated: dict[Path, bytes]) -> None:
    assert [p for p, content in generated.items() if b"\r" in content] == []


# --- T02 / T03: drift is detected and named -------------------------------------------------------


def test_e1_2_t02_manual_ts_edit_is_drift(generated: dict[Path, bytes], tmp_path: Path) -> None:
    root = mirror(generated, tmp_path)
    edited = root / TS_RELATIVE
    text = edited.read_text(encoding="utf-8")
    assert "  correlation_id: string;" in text
    edited.write_text(
        text.replace("  correlation_id: string;", "  correlationId: string;"), "utf-8"
    )
    assert drift(generated, root=root) == [TS_RELATIVE]


def test_e1_2_t03_model_change_without_regeneration_is_drift() -> None:
    class SowDocument(sow.SowDocument):  # same name, one new field, as a real model change would be
        reviewer_note: str | None = None

    roots = [(p, SowDocument if m is sow.SowDocument else m) for p, m in ROOTS]
    assert drift(generate(roots)) == [TS_RELATIVE, SOW_SCHEMA]


def test_e1_2_stale_schema_file_is_drift(generated: dict[Path, bytes], tmp_path: Path) -> None:
    root = mirror(generated, tmp_path)
    stale = root / "server/contracts/schemas/sow/old_draft.schema.json"
    stale.write_text("{}\n", encoding="utf-8")
    assert drift(generated, root=root) == [
        "server/contracts/schemas/sow/old_draft.schema.json (not generated by any registry entry)"
    ]


def test_e1_2_t02_check_command_exits_one_on_drift(
    generated: dict[Path, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = mirror(generated, tmp_path)
    (root / TS_RELATIVE).write_text("// hand edited\n", encoding="utf-8")
    monkeypatch.setattr("sbam_contracts.gen.drift", lambda files: drift(files, root=root))
    assert main(["--check"]) == 1


# --- T05: schema fidelity -------------------------------------------------------------------------


def validator(path: str) -> Draft202012Validator:
    schema = committed_schema(path)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def test_e1_2_t05_fixtures_validate_against_the_generated_schemas() -> None:
    def load(*parts: str) -> Any:
        return json.loads(fixture_path(*parts).read_text(encoding="utf-8"))

    validator("manifest/isa14_manifest").validate(load("isa14", "ms01_1_sample.json"))
    validator("manifest/skill_manifest").validate(load("isa14", "ms01_1_manifest.json"))
    validator("isatvon/sub_skill").validate(load("isa14", "ms01_1_structured.json"))
    for name in ("ms01_1_sow.json", "sow_rfq_nav9.json"):
        validator("sow/sow_document").validate(load("sow", name))


def test_e1_2_t05_masters_rows_validate_against_the_generated_schemas() -> None:
    book = openpyxl.load_workbook(
        fixture_path("masters", "masters_0_3.xlsx"), data_only=False, read_only=True
    )
    try:
        sheets = {
            ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in book.worksheets
        }
    finally:
        book.close()
    rows = parse_workbook(sheets).rows
    assert rows
    for row in rows:  # Masters 0.3 since #781; Filetype keeps its frozen schema
        payload = row.payload.model_dump(mode="json", by_alias=True)
        folder = "masters" if row.master_type.value == "FILETYPE" else "masters_v03"
        validator(f"{folder}/{row.master_type.value.lower()}").validate(payload)


def test_e1_2_t05_bad_skill_id_is_rejected_by_the_schema_pattern() -> None:
    data = json.loads(fixture_path("isa14", "ms01_1_manifest.json").read_text(encoding="utf-8"))
    data["skill_metadata"]["skill_id"] = "MS1.1_Auth"
    errors = list(validator("manifest/skill_manifest").iter_errors(data))
    assert [list(e.absolute_path) for e in errors] == [["skill_metadata", "skill_id"]]
    assert errors[0].validator == "pattern"


@pytest.mark.parametrize(("path", "model"), ROOTS, ids=[p for p, _ in ROOTS])
def test_e1_2_every_schema_is_draft_2020_12_with_an_id(path: str, model: type[BaseModel]) -> None:
    schema = committed_schema(path)
    assert schema["$schema"] == DRAFT
    assert schema["$id"].startswith(f"urn:sbam:contracts:{path}:")
    assert schema == contract_schema(model, path)


@pytest.mark.parametrize(("path", "model"), ROOTS, ids=[p for p, _ in ROOTS])
def test_e1_2_extra_forbid_maps_to_additional_properties_false(
    path: str, model: type[BaseModel]
) -> None:
    if model.model_config.get("extra") == "forbid":
        assert committed_schema(path)["additionalProperties"] is False


def test_e1_2_registry_covers_every_module_schema() -> None:
    from_modules = {
        f"{folder}/{stem}"
        for folder, module in (
            ("account_approval", account_approval),
            ("admin_licenses", admin_licenses),
            ("admin_settings", admin_settings),
            ("audit", audit),
            ("budget", budget),
            ("build", build_dashboard),
            ("build", build_timeline),
            ("build", schema_sql),
            ("code", code_view),
            ("documents", documents),
            ("email_policy", email_policy),
            ("evals", evals),
            ("identity", identity),
            ("invitations", invitations),
            ("isatvon", isatvon14),
            ("isatvon", isatvon_grid),
            ("isatvon", isatvon_macros),
            ("isatvon", isatvon_workbench),
            ("manifest", manifest),
            ("manifest", manifest_api),
            ("mocks", mocks),
            ("masters", masters),
            ("masters", masters_api),
            ("masters_v03", masters_v03),
            ("notifications", notifications),
            ("observability", observability),
            ("okf", okf),
            ("knowledge", knowledge),
            ("projects", projects),
            ("sow", sow),
            ("sow", sow_api),
            ("runs", runs),
            ("sandbox", sandbox),
            ("runtime_registry", runtime_registry),
            ("state_machines", state_machines),
            ("testgen", testgen),
            ("promptfoo", promptfoo),
            ("promptfoo", harness),
            ("held_patch", held_patch),
            ("llm_cache", llm_cache),
            ("llm_slots", llm_slots),
            ("llm_usage", llm_usage),
            ("preflight", preflight),
            ("repo", repo_catalog),
            ("repo", repo_decision),
            ("repo_choice", repo_choice),
            ("repo", repo_overlay),
            ("repo", repo_scan),
            ("workflow_registry", workflow_registry),
            ("workflow", workflow_repos),
            ("build", review),
            ("connections", connections),
            ("masters_parse", masters_parse),
            ("masters_scan", masters_scan),
            ("request_change", request_change),
            ("workflow_commit", workflow_commit),
            ("staging", staging),
            ("workflow_versions", workflow_versions),
            ("exports", exports),
            ("rules_workspace", rules_workspace),
            ("schema_review", schema_review),
        )
        for stem in module.schemas()
    }
    assert from_modules | {"problem_detail"} == {path for path, _ in ROOTS}


# --- T06 / T07: TypeScript quality ----------------------------------------------------------------


def test_e1_2_t06_no_any_in_the_generated_typescript(ts: str) -> None:
    assert re.findall(r":\s*any\b|<any>|\bany\[\]|as any\b", ts) == []


def test_e1_2_header_says_generated_and_carries_the_source_hash(ts: str) -> None:
    assert ts.startswith("// GENERATED — DO NOT EDIT.")
    assert f"// source-{sha256_of(ts_bundle())}\n" in ts


def test_e1_2_t07_skill_manifest_version_pattern_and_enum_unions(ts: str) -> None:
    meta = interface(ts, "SbamSkillMetadata")
    assert "Pattern: `^\\d+\\.0\\.\\d+$`" in meta
    assert "  status: ManifestStatus;" in meta
    assert '  skill_type: "Deterministic_Loopy_MCP";' in meta
    assert re.search(
        r'export type ManifestStatus = "DRAFT" \| "VALIDATING" \| "APPROVED" \| "SUPERSEDED";',
        ts,
    )
    assert re.search(r'export type ErrorCode =\n  \| "VALIDATION_ERROR"', ts)


@pytest.mark.parametrize(("path", "model"), ROOTS, ids=[p for p, _ in ROOTS])
def test_e1_2_every_root_field_is_in_its_typescript_interface(
    ts: str, path: str, model: type[BaseModel]
) -> None:
    block = interface(ts, model.__name__)
    for name in committed_schema(path)["properties"]:
        key = re.escape(name) if name.isidentifier() else re.escape(json.dumps(name))
        assert re.search(rf"^  {key}\??:", block, re.MULTILINE), f"{model.__name__}.{name}"
