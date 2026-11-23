# P3H · Hard · Motor Claims Intake, Fraud Screening and Adjudication Platform

**Client:** Aurelia Mutual Insurance (Insurance (motor, personal lines))  
**Objective:** Automate motor claims from first notice of loss to settlement payment: intake validation, coverage, fraud screening, damage and payout adjudication, adjuster routing and claimant communication, under FCA Consumer Duty and GDPR constraints.

Shape: 4 Macro Skill(s), 9 Sub-Skill(s), 10 input documents.

## Input (what the FDE uploads)

| File | What it is |
|---|---|
| `01_RFP_Claims_Transformation.docx` | Client RFP with capability requirements |
| `02_Master_Services_SOW_Draft.pdf` | MSA schedule 2 draft SOW |
| `03_Claims_Handling_Procedure.md` | Operational claims procedure CHP-07 |
| `04_Fraud_Rules_Catalogue.xlsx` | Weighted fraud rules and bands |
| `05_Policy_and_Claims_Schema.sql` | Client base schema (becomes the workflow base schema) |
| `06_Claims_Core_API_OpenAPI.yaml` | Claims Core API (OpenAPI 3) |
| `07_Sample_FNOL_Claims.json` | Anonymised sample claims |
| `08_Payout_and_Authority_Matrix.csv` | Authority limits and excess defaults |
| `09_Regulatory_Constraints_FCA_GDPR.txt` | FCA / GDPR / payment constraints |
| `10_Stakeholder_Email_Thread.eml` | Stakeholder decisions thread |
| `admin_masters/Admin_Masters_Aurelia_Masters_0.3.xlsx` | Admin masters (uploaded by the Admin, not the FDE): Organization, Rules, Agents, Skills, Tooling + the frozen 43-row Filetype tab. Same columns as the BuLLM Admin Master Tabs sheet; checked with SBAM's own importer checks |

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
| MS01.1_FNOL_Intake_Validator | 1 | 4 passed | `20f0134a68a08987…` |
| MS01.2_Policy_Coverage_Verifier | 1 | 4 passed | `b1aa91690a3cc120…` |
| MS02.1_Fraud_Rule_Scorer | 1 | 4 passed | `07149357413a0038…` |
| MS02.2_Duplicate_Claim_Detector | 1 | 3 passed | `3e55f979688b4301…` |
| MS03.1_Damage_Estimate_Validator | 1 | 4 passed | `90778c8af7b6e8ab…` |
| MS03.2_Payout_Calculator | 2 | 4 passed | `ad1de5548615abdc…` |
| MS03.3_Adjuster_Assignment_Router | 1 | 4 passed | `3437787f3767d196…` |
| MS04.1_Settlement_Payment_Instructor | 1 | 4 passed | `3cb509166921795b…` |
| MS04.2_Claimant_Notification_Dispatcher | 1 | 4 passed | `8db7f47817a024b3…` |

Export zip SHA-256: `58b02eed6be1e2a6660d509a2492fa200505cce8fc6362e60b487eac18680738`

## What was really executed vs. illustrated

- **Really run:** code rendered with SBAM's own `fastmcp-loopy` 1.0.1 templates; AST gate; Ruff, Black, MyPy `--strict`, Bandit with the SBAM gate configs; import resolution with FastMCP installed; every loop scenario executed against the generated code (action → independent check → gates per pass).
- **Illustrated (not run):** ClamAV scans, Cognee graph extraction, LLM calls (SOW, ISATVON, codegen, testgen, corrector), CubeSandbox MicroVMs, image digests. Records mark these `simulated` or `sample`.
- All companies, people, emails and data are fictional.
