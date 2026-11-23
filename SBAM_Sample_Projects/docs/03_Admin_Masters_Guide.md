# 03 · Admin masters: reference sheet, SBAM import format and the synthetic data

## 1. The reference sheet

**"BuLLMind - BAM - Admin Master Tabs 0.2"** (Google Sheets) is the BuLLM common masters catalog: Marketing and Manufacturing records, snapshot of 26 Oct 2026. Hierarchy (reference direction only): **Organization > Agents > Skills > Rules > Tools > Filetype**.

| Tab in the sheet | Blocks inside it | Columns |
|---|---|---|
| README | | Layout, hierarchy and source notes |
| Organisations | **Organisations** table | Org ID · Company / Type · Brand Properties · Location · Certifications · Company Segment / Niche / Offerings · Customers / Audience · Employees / Job Role · Data Sources · Systems / tools (Software) · Assets (Hardware) · FDE Notes · Documents · Artifacts |
| | **Rules Engine** table (below the orgs) | Rule ID · Rule / Type / Description · Source / approval / evidence · Org / Skills mapping + enforcement / gate · Stop / review condition · Owner / version · Status · Effective / expiry · Skill ref |
| Skills | | Skill ID · Skill · I · Instruction · S · Source data · A · Automation · T · Tech stack · V · Variables · O · Outcome · N · Next · References |
| Tool Factory | **Tools** table (185 rows) | Tooling ID · Tool Name · Category · Links / Path · Owner / access · Status · Source version / checked_at · Refresh Frequency · Record type · Source tab · BuLLM badge · License |
| | **Agents & Assistants** table (below the tools) | Agent ID · Agent Name · Kind · Type · Reference · Source · Tools · Model |

Every table has a header row, then a description row, then data.

## 2. What SBAM imports (Masters 0.3)

`POST /api/v1/admin/masters/import` reads one `.xlsx` in the **Masters 0.3** layout (ADR 0029, `sbam_contracts/masters_v03.py`, `masters_workbook.py`):

| SBAM tab | Comes from the sheet's… | Notes |
|---|---|---|
| README | README | Frozen text from SBAM's `template.xlsx` |
| Organization | Organisations table | Same 14 columns |
| Rules | Rules Engine block | Same 9 columns. Status leading word: `Active`/`Approved` → APPROVED; `Retired`/`Archived` → RETIRED; anything else → PROPOSED |
| Agents | Agents & Assistants block | Same 8 columns. Kind `Agent` → `AG-` ids, `Assistant` → `AS-` ids |
| Skills | Skills | Same 10 columns |
| Tooling | Tool Factory tools | First 11 columns; **License is not a 0.3 column** |
| Filetype | (platform) | The frozen 43 rows; must match exactly, or the import fails with 403 FILETYPE_FROZEN |

Each tab has row 1 `Metadata | 1 | 2 | …`, row 2 the column names, row 3 `Description | …`, and data from row 4. The importer:
1. Enforces the 15 MB limit.
2. Runs a ClamAV scan.
3. Checks the xlsx container and zip-bomb limits.
4. Reads read-only (no formulas evaluated).
5. Checks the frozen structure (422 STRUCTURE_MISMATCH with a diff).
6. Checks the Filetype rows.
7. Upserts: a new version for each changed payload, all-or-nothing.

## 3. The synthetic masters in this pack

Each project has `input/admin_masters/Admin_Masters_<Client>_Masters_0.3.xlsx`.

How they were built:
- Built on SBAM's own `server/api/sbam_api/masters/template.xlsx`, written the way `exporter._write_rows` writes (text cells only).
- Verified with SBAM's own `validate_structure` and `parse_workbook`, the same checks the importer runs.
- Cell texts follow the reference sheet's conventions:
  - `Rule / Type: …; Description: …`
  - `Org: …; Skills: …; Inputs: …; Enforce: …; Gate: …`
  - Certificate, then validity on the next line.
  - Four stacked Customers / Suppliers / Audience / Other lines.
  - `Trigger · …` in A · Automation.
  - `Effective: dd-mm-yyyy; Expiry: …; Review: …`

| Project | Organization | Rules | Agents + Assistants | Skills | Tooling | Filetype |
|---|---|---|---|---|---|---|
| P1E (easy) | 3 (HQ + 2 clinics) | 4 (all Active) | 1 agent + 1 assistant | 2 | 4 | 43 frozen |
| P2M (medium) | 4 (group HQ + UK, NL, Customs entities) | 7 (6 Active + 1 proposed edge case) | 3 agents (1 proposed) + 1 assistant | 5 | 6 | 43 frozen |
| P3H (hard) | 5 (HQ + 3 regional hubs + SIU) | 16 (14 Active + 2 proposed edge cases) | 6 agents (1 proposed, 1 third-party MCP) + 2 assistants | 9 | 8 | 43 frozen |

How the IDs join up end to end:
- **Agents:** each Macro Skill's `agent_ref` (e.g. `AG-CLM-01`) is an Agents row.
- **Skills:** each Sub-Skill's `skill_ref` (e.g. `SK-CLM-FNOL-01`) is a Skills row.
- **Rules:** each Sub-Skill's rule references (e.g. `RULE-SIU-002`) are Rules rows whose `Skill ref` points back to those skills.
- **Tooling:** rows reuse real Tool Factory ids from the reference catalog (TF-11 MCP reference servers, TF-12 Postgres MCP Pro, TF-19 PaddleOCR, TF-23 OCRmyPDF, TF-29 pdf, TF-30 xlsx, TF-40 FastAPI, TF-43 SAP OData, TF-46 Stripe). FastMCP is added as `TF-C01`.
- **Organization:** `Data Sources` lists the project's own input documents.
- **Knowledge:** the masters snapshot in `output/02_knowledge/okf-bundle/masters.jsonl` is exactly what SBAM's parser read from the workbook, and its hash is the manifests' `master_snapshot_sha256`.

All organisations, people, addresses and identifiers are fictional.
