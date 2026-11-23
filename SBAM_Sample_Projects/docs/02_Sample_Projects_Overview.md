# 02 · Sample projects overview

Three complete SBAM sample projects, one per difficulty level. Each has `input/` (client documents + admin masters) and `output/` (everything SBAM produces).

| ID | Level | Project | Folder | Input docs | Admin masters rows | Macro Skills | Sub-Skills | Loop scenarios | Corrections | Detail doc |
|---|---|---|---|---|---|---|---|---|---|---|
| P1E | Easy | Staff Leave Request Automation | `P1E_Leave_Request_Automation/` | 5 | Organization 3, Rules 4, Agents 2, Skills 2, Tooling 4 + Filetype 43 | 1 | 2 | 7 | 0 | [05_P1E_Easy_Detailed.md](05_P1E_Easy_Detailed.md) |
| P2M | Medium | Accounts Payable Invoice Processing Automation | `P2M_Invoice_Processing_Automation/` | 7 | Organization 4, Rules 7, Agents 4, Skills 5, Tooling 6 + Filetype 43 | 2 | 5 | 17 | 0 | [06_P2M_Medium_Detailed.md](06_P2M_Medium_Detailed.md) |
| P3H | Hard | Motor Claims Intake, Fraud Screening and Adjudication Platform | `P3H_Motor_Claims_Adjudication_Platform/` | 10 | Organization 5, Rules 16, Agents 8, Skills 9, Tooling 8 + Filetype 43 | 4 | 9 | 35 | 1 | [07_P3H_Hard_Detailed.md](07_P3H_Hard_Detailed.md) |

## How difficulty increases

| Dimension | P1E Easy | P2M Medium | P3H Hard |
|---|---|---|---|
| Domain | HR leave requests | Accounts payable | Motor insurance claims |
| Documents | 5 (md, docx, pdf, csv, txt) | 7 (+ xlsx, yaml OpenAPI, eml) | 10 (+ client SQL schema, JSON, regulatory text, 3-message thread) |
| Admin masters | 3 orgs · 4 rules | 4 orgs (3 entities) · 7 rules incl. edge case | 5 orgs (hubs + SIU) · 16 rules incl. 2 edge cases |
| Modules / skills | 1 / 2 | 2 / 5 | 4 / 9 |
| Logic | single-table thresholds | cross-table joins, three-way match, segregation of duties, retries that succeed later | weighted scoring, regulatory gates (FCA, GDPR), authority limits, capacity routing, idempotent payments |
| Build path | clean | clean | one AST_NO_MANUAL_LOOP failure fixed by the corrector |

## Folder layout (per project)

```text
<ID>_<Project>/
├── README.md
├── input/
│   ├── 01_… 10_…              client documents
│   └── admin_masters/         Admin_Masters_<Client>_Masters_0.3.xlsx
└── output/
    ├── 01_ingestion/          ingestion_report.json, masters_import_report.json
    ├── 02_knowledge/okf-bundle/  bundle.json, entities.jsonl, relations.jsonl, chunks.jsonl, masters.jsonl, coverage.json
    ├── 03_sow/                sow_v2_approved.json/.md, sow_approval_record.json
    ├── 04_isatvon_breakdown/  isatvon_breakdown.json, isatvon_grid_export.xlsx
    ├── 05_build_and_test/<skill>/  build_record, gate_results, test_dataset, promptfoo_suite.yaml, sandbox_run, certification (+ correction/)
    ├── 06_certification/      macro_certifications, workflow_certification, version_record
    └── 07_export_package/     export_<wf>_1.0.0.zip + unpacked: workflow_manifest.json, schema.sql, skills/<id>/{manifest.json, loop_spec.json, code/*.py},
                               tools.json, image.json, ui_bundle.json, evidence_index.json, sbom.cdx.json, .env.example, CHECKSUMS.sha256
```
