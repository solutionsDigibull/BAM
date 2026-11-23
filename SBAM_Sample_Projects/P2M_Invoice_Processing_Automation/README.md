# P2M · Medium · Accounts Payable Invoice Processing Automation

**Client:** Meridian Freight Ltd (Logistics and freight forwarding)  
**Objective:** Take supplier invoices from intake to an approved, three-way-matched payment request with no manual keying and a complete audit trail.

Shape: 2 Macro Skill(s), 5 Sub-Skill(s), 7 input documents.

## Input (what the FDE uploads)

| File | What it is |
|---|---|
| `01_Client_Requirements_Brief.docx` | Requirements brief with AP control list |
| `02_Draft_Statement_of_Work.md` | Draft SOW v0.3 |
| `03_AP_Policy_and_Delegation_of_Authority.pdf` | AP policy and approval bands |
| `04_Vendor_Master_Extract.xlsx` | Vendor master and approver extract |
| `05_Sample_Invoices_October.csv` | Sample invoice batch |
| `06_ERP_Purchase_Order_API.yaml` | ERP purchasing API (OpenAPI 3) |
| `07_CFO_Email_Thread.eml` | CFO decisions on control points |
| `admin_masters/Admin_Masters_Meridian_Masters_0.3.xlsx` | Admin masters (uploaded by the Admin, not the FDE): Organization, Rules, Agents, Skills, Tooling + the frozen 43-row Filetype tab. Same columns as the BuLLM Admin Master Tabs sheet; checked with SBAM's own importer checks |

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
| MS01.1_Invoice_Field_Validator | 1 | 4 passed | `789cb74cc03ec021…` |
| MS01.2_Duplicate_Invoice_Detector | 1 | 3 passed | `2bd72f6feb4e2947…` |
| MS01.3_Vendor_Master_Matcher | 1 | 3 passed | `53ddda98fce43ee6…` |
| MS02.1_Three_Way_Match_Validator | 1 | 4 passed | `79fa7a3135187b2e…` |
| MS02.2_Approval_Router | 1 | 3 passed | `5c2d611a76f9908b…` |

Export zip SHA-256: `9836254643afadac4208a795b6b24133eaa761878018bb06d5cf8e54be599b12`

## What was really executed vs. illustrated

- **Really run:** code rendered with SBAM's own `fastmcp-loopy` 1.0.1 templates; AST gate; Ruff, Black, MyPy `--strict`, Bandit with the SBAM gate configs; import resolution with FastMCP installed; every loop scenario executed against the generated code (action → independent check → gates per pass).
- **Illustrated (not run):** ClamAV scans, Cognee graph extraction, LLM calls (SOW, ISATVON, codegen, testgen, corrector), CubeSandbox MicroVMs, image digests. Records mark these `simulated` or `sample`.
- All companies, people, emails and data are fictional.
