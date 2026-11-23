# 04 · How to use these packs with SBAM

## A. As a manual end-to-end test (UAT script)

| Step | Who | Where | Use from the pack | Expected (compare with `output/`) |
|---|---|---|---|---|
| 1 | Super-admin | Admin → Tenants | Client name from the project README | Tenant created |
| 2 | Admin | Admin → Projects | Project title, client | Project created, FDE assigned; pipeline `IDLE` |
| 3 | Admin | Admin → Masters → Import | `input/admin_masters/*.xlsx` | Import report like `output/01_ingestion/masters_import_report.json` (row counts per master) |
| 4 | FDE | Workbench → Ingestion → Upload | every file in `input/` (not the masters) | Each file PARSED; compare `01_ingestion/ingestion_report.json` |
| 5 | System | Context | (automatic) | Knowledge version READY; OKF bundle like `02_knowledge/okf-bundle/` |
| 6 | FDE | Workbench → Scope (SOW) | (review) | SOW with 9 sections and citations; compare `03_sow/sow_v2_approved.md`. Approve |
| 7 | FDE | Workbench → Grid (ISATVON) | (review) | Same Macro / Sub-Skill ids and V bounds as `04_isatvon_breakdown/isatvon_grid_export.xlsx`. Click **Generate** |
| 8 | System | Validation / Build | (automatic) | Per Sub-Skill gates and loop scenarios like `05_build_and_test/<skill>/`; P3H's `MS03.2_Payout_Calculator` shows one correction cycle |
| 9 | FDE | Certify / Commit | | Workflow 1.0.0 certified and frozen; compare `06_certification/` |
| 10 | FDE | Versions → Export | | Zip with the same entry list as `07_export_package/export_*.zip` (hashes will differ: LLM output and timestamps differ) |

LLM steps (SOW, ISATVON, code bodies, tests) are non-deterministic. Compare **structure, IDs, bounds and outcomes**, not exact text.

## B. As fixtures for automated tests

- **Ingestion:** feed `input/` files to `DocumentIngestion`; each one exercises a different loader (md, txt, csv, pdf, docx, xlsx, eml, json, yaml, sql).
- **Masters:** the workbooks are valid importer inputs. Mutate a header to test `STRUCTURE_MISMATCH`, or a Filetype row to test `FILETYPE_FROZEN`.
- **Contracts:** `07_export_package/*/skills/*/manifest.json` are complete `SkillManifest` examples, and `workflow_manifest.json` is a complete `WorkflowManifest`.
- **Code and gates:** `skills/*/code/` is template-conformant `fastmcp-loopy` 1.0.1 output that passes AST, Ruff, Black, MyPy `--strict`, Bandit and import resolution with SBAM's gate configs. P3H's `correction/attempt-1_action_tool.py` is a ready-made `AST_NO_MANUAL_LOOP` failure.
- **Loop harness:** `05_build_and_test/*/test_dataset.json` holds the inputs, seed state (list values = a different value on each pass) and expected outcome (`SUCCESS`, `ESCALATED`, `NO_OP`, sometimes with an exact pass count).

## C. Re-verifying a pack

```bash
cd SBAM_Sample_Projects/<project>/output/07_export_package/<workflow>_1.0.0
sha256sum -c CHECKSUMS.sha256          # every file matches
```

## D. What was really executed vs. illustrated

| Really run while generating | Illustrated in SBAM's format (not run) |
|---|---|
| Rendering with SBAM's own `fastmcp-loopy` 1.0.1 Jinja2 templates and filters | ClamAV scans |
| AST gate (8 checks), Ruff, Black, MyPy `--strict`, Bandit, import resolution with FastMCP | Cognee graph extraction |
| Every loop scenario against the generated code (action → independent check → gates, per pass) | LLM calls (sbam-sow, -isatvon, -codegen, -testgen, -corrector) |
| Masters workbook structure and row checks with SBAM's own parser | CubeSandbox MicroVMs, image digests, DB writes |
| RFC 8785 manifest hashing, deterministic export zip, checksums | Keycloak, Temporal |
