# SBAM sample projects: P1E (easy), P2M (medium), P3H (hard)

**Detailed documentation:** [docs/00_INDEX.md](docs/00_INDEX.md): BAM repo analysis, admin masters guide, how to use with SBAM, and one detailed doc per project.

Three complete sample projects for **SBAM** (Skills Build Acceleration Manager, solutionsDigibull/BAM).
Each has an `input/` folder (the client documents an FDE uploads) and an `output/` folder (everything SBAM produces, stage by stage, ending in the certified, frozen export package).

| ID | Level | Project | Input docs | Admin masters | Macro Skills | Sub-Skills | Loop scenarios | Correction cycle |
|---|---|---|---|---|---|---|---|---|
| P1E | Easy | [Staff Leave Request Automation](P1E_Leave_Request_Automation/README.md) | 5 | `Admin_Masters_Brightleaf_Masters_0.3.xlsx` | 1 | 2 | 7 (all pass) | - |
| P2M | Medium | [Accounts Payable Invoice Processing Automation](P2M_Invoice_Processing_Automation/README.md) | 7 | `Admin_Masters_Meridian_Masters_0.3.xlsx` | 2 | 5 | 17 (all pass) | - |
| P3H | Hard | [Motor Claims Intake, Fraud Screening and Adjudication Platform](P3H_Motor_Claims_Adjudication_Platform/README.md) | 10 | `Admin_Masters_Aurelia_Masters_0.3.xlsx` | 4 | 9 | 35 (all pass) | MS03.2_Payout_Calculator |

## Layout

```text
<ID>_<Project>/
├── README.md
├── input/                      5-10 client documents (md, docx, pdf, xlsx, csv, eml, yaml, sql, json)
│   └── admin_masters/        Admin masters workbook (Masters 0.3): Organization, Rules, Agents, Skills, Tooling, Filetype
└── output/
    ├── 01_ingestion/            scan + type + loader + parse report per file
    ├── 02_knowledge/okf-bundle/ OKF bundle: bundle.json, entities, relations, chunks (full text), masters, coverage
    ├── 03_sow/                  approved SOW (JSON + Markdown, with citations) + approval record
    ├── 04_isatvon_breakdown/    Macro Skills -> Sub-Skills with full ISATVON 1.4 + workbench grid export (xlsx)
    ├── 05_build_and_test/       per Sub-Skill: build record, gate results, test dataset, Promptfoo suite, loop-harness traces, certification
    ├── 06_certification/        macro + workflow certification, version record (1.0.0, FROZEN)
    └── 07_export_package/       export_<workflow>_1.0.0.zip + the same files unpacked:
                                 workflow_manifest.json, schema.sql, skills/<id>/{manifest.json, loop_spec.json, code/*.py},
                                 tools.json, image.json, ui_bundle.json, evidence_index.json, sbom.cdx.json, .env.example, CHECKSUMS.sha256
```

## How the difficulty grows

- **P1E (easy):** one module, two skills, simple thresholds, 5 plain documents.
- **P2M (medium):** two modules, five skills, cross-table checks (three-way match, segregation of duties), retries that succeed on a later pass, an OpenAPI spec and an email thread among 7 documents.
- **P3H (hard):** four modules, nine skills, regulatory constraints (FCA Consumer Duty, GDPR), weighted fraud scoring, a client-supplied base schema, 10 mixed-format documents, and one skill whose first code attempt fails the AST gate (manual `while` loop) and is fixed by the corrector on attempt 2.

## Admin masters

Each `input/admin_masters/` workbook uses the same columns as the BuLLM *Admin Master Tabs 0.2* sheet, split into the tabs SBAM's importer expects (`POST /admin/masters/import`, Masters 0.3, ADR 0029): Organization, Rules (the sheet's Rules Engine block), Agents (the Agents & Assistants block), Skills, Tooling (Tool Factory, without the License column) and the frozen 43-row Filetype tab. It is built on SBAM's own `template.xlsx` and passes SBAM's own structure and row checks. Rows reference real Tool Factory ids (TF-12, TF-29, ...) and the skills/agents/rules the SOW and manifests use, so the IDs join up end to end.

## Honest notes

- Generated code uses SBAM's real `fastmcp-loopy` 1.0.1 templates and filters. The AST gate, Ruff, Black, MyPy `--strict`, Bandit (with SBAM's gate configs) and import resolution really ran on it, and every loop scenario was executed against it.
- Not run here: ClamAV, Cognee, the LLM calls, CubeSandbox MicroVMs. The files they would produce are written in SBAM's formats and marked `simulated` or `sample`. Image digests are placeholders.
- Every company, person, address and record is fictional.
