# P1E · Easy · Staff Leave Request Automation

**Client:** Brightleaf Dental Group (Healthcare (dental clinics))  
**Objective:** Validate staff leave requests against policy and balances, then notify the approver, with a full audit trail.

Shape: 1 Macro Skill(s), 2 Sub-Skill(s), 5 input documents.

## Input (what the FDE uploads)

| File | What it is |
|---|---|
| `01_Client_Requirements.md` | Client requirements and functional list |
| `02_Draft_SOW_from_Client.docx` | Client's draft statement of work |
| `03_Leave_Policy_2026.pdf` | HR leave policy (rules source) |
| `04_Employee_Leave_Balances.csv` | Leave balance extract (sample data) |
| `05_Kickoff_Meeting_Notes.txt` | Kick-off meeting notes with decisions |
| `admin_masters/Admin_Masters_Brightleaf_Masters_0.3.xlsx` | Admin masters (uploaded by the Admin, not the FDE): Organization, Rules, Agents, Skills, Tooling + the frozen 43-row Filetype tab. Same columns as the BuLLM Admin Master Tabs sheet; checked with SBAM's own importer checks |

## Output (what SBAM produces, by pipeline stage)

| Folder | Pipeline stage | Contents |
|---|---|---|
| `01_ingestion/` | DocumentIngestion | Per-file scan, type, loader, parse status |
| `02_knowledge/okf-bundle/` | build_knowledge + build_okf_bundle | `bundle.json`, `entities.jsonl`, `relations.jsonl`, `chunks.jsonl` (full text), `masters.jsonl`, `coverage.json` |
| `03_sow/` | generate_sow → FDE edit → approve | Approved SowDocument (JSON + Markdown) with citations, approval record |
| `04_isatvon_breakdown/` | extract_macro_skills / extract_sub_skills | Structured ISATVON 1.4 per Sub-Skill + the workbench grid export (xlsx) |
| `05_build_and_test/<skill>/` | SubSkillBuild | Build record, gate results, test dataset, Promptfoo suite, loop-harness run traces, certification |
| `06_certification/` | certify_macros → certify_workflow → freeze | Macro + Workflow certification, version record |
| `07_export_package/` | ExportVersion | The export zip (`CHECKSUMS.sha256` last, fixed timestamps) and the same files unpacked |

Inside the export package:

```text
workflow_manifest.json   the frozen Workflow manifest (RFC 8785 canonical)
schema.sql               all declared tables + append-only handoff triggers
skills/<skill_id>/manifest.json    ISATVON 1.4 Skill Manifest + sbam_build_record
skills/<skill_id>/loop_spec.json   the 5 loop bounds compiled
skills/<skill_id>/code/           server.py, models.py, action_tool.py, check_tool.py, state.py, state_handoff.py
tools.json, image.json, ui_bundle.json, evidence_index.json, sbom.cdx.json, .env.example (names only), CHECKSUMS.sha256
```

## Build summary

| Sub-Skill | Code attempts | Loop scenarios | Bundle SHA-256 |
|---|---|---|---|
| MS01.1_Leave_Request_Validator | 1 | 4 passed | `15992d345eb603c1…` |
| MS01.2_Leave_Approval_Notifier | 1 | 3 passed | `532a2fd85573cf79…` |

Export zip SHA-256: `5354ecee2da41f09d301ea86b65af4b28133b5daf380279f52dd45581eeeccb3`

## What was really executed vs. illustrated

- **Really run:** code rendered with SBAM's own `fastmcp-loopy` 1.0.1 templates; AST gate; Ruff, Black, MyPy `--strict`, Bandit with the SBAM gate configs; import resolution with FastMCP installed; every loop scenario executed against the generated code (action → independent check → gates per pass).
- **Illustrated (not run):** ClamAV scans, Cognee graph extraction, LLM calls (SOW, ISATVON, codegen, testgen, corrector), CubeSandbox MicroVMs, image digests. Records mark these `simulated` or `sample`.
- All companies, people, emails and data are fictional.
