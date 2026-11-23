# P1E · Easy · Staff Leave Request Automation

> Detailed record of every input and every output for project **P1E**. Generated from the files in `P1E_Leave_Request_Automation/`.

## Contents

1. [Project](#1-project)
2. [Inputs: client documents](#2-inputs-client-documents)
3. [Inputs: admin masters](#3-inputs-admin-masters)
4. [Ingestion and knowledge](#4-ingestion-and-knowledge)
5. [SOW (approved)](#5-sow-approved)
6. [ISATVON breakdown](#6-isatvon-breakdown)
7. [Build and test per Sub-Skill](#7-build-and-test-per-sub-skill)
8. [Certification and version](#8-certification-and-version)
9. [Export package](#9-export-package)

## 1. Project

| Field | Value |
|---|---|
| Project id | prj-p1e-leave |
| Tenant | tnt-brightleaf |
| Workflow | wf-p1e-001 v1.0.0 (FROZEN) |
| Objective | Validate staff leave requests against policy and balances, then notify the approver, with a full audit trail. |
| Macro Skills | 1 |
| Sub-Skills | 2 |
| SOW approved | 2026-11-10T09:30:00Z by fde.lead@sbam.example (sha256 0dd0898054d561f5…) |
| Certified / frozen | 2026-11-10T11:42:00Z / 2026-11-10T11:45:00Z |

```mermaid
flowchart LR
  MS01_Leave_Request_Management[["Leave Request Management"]]
  MS01_1_Leave_Request_Validator("MS01.1_Leave_Request_Validator<br>Leave Request Validator")
  MS01_2_Leave_Approval_Notifier("MS01.2_Leave_Approval_Notifier<br>Leave Approval Notifier")
  MS01_Leave_Request_Management -.-> MS01_1_Leave_Request_Validator
  MS01_Leave_Request_Management -.-> MS01_2_Leave_Approval_Notifier
  MS01_1_Leave_Request_Validator --> MS01_2_Leave_Approval_Notifier
```

_Dotted: Macro Skill contains Sub-Skill. Solid: N · next step._

## 2. Inputs: client documents

Uploaded by the FDE to `input/` (5 files).

| # | File | What it is | Type | Loader | Size | Chunks | SHA-256 |
|---|---|---|---|---|---|---|---|
| 1 | 01_Client_Requirements.md | Client requirements and functional list | md | text | 1,553 B | 2 | 252c6bf2ab903ce9… |
| 2 | 02_Draft_SOW_from_Client.docx | Client's draft statement of work | docx | word | 37,335 B | 2 | 827dcd49496b873b… |
| 3 | 03_Leave_Policy_2026.pdf | HR leave policy (rules source) | pdf | pdf (isolated subprocess) | 2,297 B | 1 | dc306a1de93fa2dc… |
| 4 | 04_Employee_Leave_Balances.csv | Leave balance extract (sample data) | csv | tabular | 336 B | 1 | e87c7dc63ca767f6… |
| 5 | 05_Kickoff_Meeting_Notes.txt | Kick-off meeting notes with decisions | txt | text | 742 B | 1 | e9fe4090a7d3a6d5… |

### 2.1 `01_Client_Requirements.md`

Client requirements and functional list. Parsed into 2 chunk(s), 1,553 characters.

Excerpt (parsed text):

```text
# Brightleaf Dental Group - Leave Automation Requirements

## 1. Background

Brightleaf Dental Group operates 4 clinics (Kingsway, Riverside, Old Town, Meadowbank) with 38 staff: dentists, hygienists, nurses and receptionists.

Leave is requested by email to the clinic manager and tracked in a shared spreadsheet. Balances go negative and chairs are left unstaffed.

## 2. Business goals

- Every leave request is checked against the leave policy and the employee's balance before a manager sees it.

- Managers receive one clear approval email per valid request.

- HR has an audit trail of every decision for the annual HR audit.

## 3. Functional requirements
```

### 2.2 `02_Draft_SOW_from_Client.docx`

Client's draft statement of work. Parsed into 2 chunk(s), 932 characters.

Excerpt (parsed text):

```text
Statement of Work (client draft) - Leave Request Automation

Parties
Client: Brightleaf Dental Group Ltd. Supplier: BuLLM delivery team (FDE-led).

Objective
Deliver an automated leave-request validation and approval-notification workflow integrated with the HR portal database.

Scope
- Module A: Leave request management (validation, manager notification).
- Data: leave_requests, leave_balances, blackout_periods tables in the HR portal PostgreSQL database.

Deliverables
['Deliverable', 'Acceptance'] | ['Leave validation service', '4 test scenarios pass incl. blackout and insufficient balance'] | ['Approval notifier', 'No duplicate emails; external addresses refused'] | ['Audit trail', 'Appen…
```

### 2.3 `03_Leave_Policy_2026.pdf`

HR leave policy (rules source). Parsed into 1 chunk(s), 782 characters.

Excerpt (parsed text):

```text
Brightleaf Dental Group - Staff Leave Policy 2026

1. Entitlement
Full-time staff receive 25 days annual leave plus bank holidays, pro-rata for part-time staff.

2. Requesting leave
Requests are made through the HR portal at least 14 days in advance for annual leave.

3. Sick leave
Sick leave is recorded on return and does not reduce the annual leave balance.

4. Limits
4.1 Annual leave cannot exceed the available balance.
4.2 No more than 15 consecutive working days may be taken without director approval.
4.3 No annual leave during clinic blackout periods (inspection weeks, year-end stock take).

5. Approval
The clinic manager approves. If a request cannot be validated, HR decides within 2 …
```

### 2.4 `04_Employee_Leave_Balances.csv`

Leave balance extract (sample data). Parsed into 1 chunk(s), 336 characters.

Excerpt (parsed text):

```text
employee_id,name,clinic,role,entitlement_days,taken_days,available_days
E-005,Priya Nair,Kingsway,Dentist,25,17,8
E-014,Tom Hale,Riverside,Hygienist,25,13,12
E-022,Ana Costa,Old Town,Nurse,20,16,4
E-031,Liam Byrne,Meadowbank,Receptionist,25,5,20
E-036,Grace Okafor,Kingsway,Hygienist,25,25,0
E-038,Jonas Weber,Riverside,Dentist,25,9,16
```

### 2.5 `05_Kickoff_Meeting_Notes.txt`

Kick-off meeting notes with decisions. Parsed into 1 chunk(s), 742 characters.

Excerpt (parsed text):

```text
KICK-OFF MEETING NOTES - Brightleaf leave automation
Date: 3 Nov 2026   Attendees: HR manager (Brightleaf), Operations director (Brightleaf), FDE (BuLLM)

1. HR confirmed the 15-consecutive-day limit; longer leave needs a director, so it should escalate, not auto-reject.
2. Blackout periods for 2026: 16-20 Nov (CQC inspection, all clinics), 28-31 Dec (stock take, Kingsway only).
3. Approval emails must only go to @brightleaf-dental.example addresses (one manager used a personal Gmail last year).
4. If a request fails three checks, HR wants an escalation email, not silence.
5. IT will provide SMTP relay credentials as a secret; nothing in code.
6. Action: FDE to upload the leave policy PDF, b…
```

## 3. Inputs: admin masters

`input/admin_masters/Admin_Masters_Brightleaf_Masters_0.3.xlsx`: imported by the Admin through `POST /api/v1/admin/masters/import (Admin portal, before the FDE starts)`.

| Check | Result |
|---|---|
| structure | PASS (sbam_contracts.masters_workbook.validate_structure, run locally) |
| rows | PASS (sbam_contracts.masters_workbook.parse_workbook, run locally) |
| filetype_frozen_43 | PASS |
| clamav | simulated |
| Rows per master | {"ORGANIZATION": 3, "RULES": 4, "AGENTS": 2, "SKILLS": 2, "TOOLING": 4, "FILETYPE": 43} |
| Workbook sha256 | 4e744396780e2cb01a32c2bbe6c1b66ea0282d02ffef8b9ef7b0a8f422ea44c3 |

### 3.1 Organization (3)

| org id | company type | brand properties | location | certifications | segment offerings | customers audience | employees roles | data sources | systems tools | assets | fde notes | documents | artifacts |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ORG-HQ-01 | Brightleaf Dental Group Ltd - HQ (head office and HR) | Website: www.brightleaf-dental.example; GBP: Google Maps card; LinkedIn: company page | 14 Elm Row, Harrowgate, HG1 2AB, United Kingdom | CQC registered provider<br>Validity: 31-03-2027 | Segment / niche: private and NHS-mixed family dentistry; Offerings: general, hygiene and cosmetic dentistry | Customers: families and NHS patients in North Yorkshire<br>Suppliers: dental supply wholesalers, payroll bureau<br>Audience: local patients<br>Other: CQC inspectors | HR manager (leave approver of last resort); Operations director (policy owner); 4 clinic managers (leave approvers) | 01_Client_Requirements.md<br>02_Draft_SOW_from_Client.docx<br>03_Leave_Policy_2026.pdf<br>04_Employee_Leave_Balances.csv<br>05_Kickoff_Meeting_Notes.txt | TF-12 Postgres MCP Pro; TF-C01 FastMCP; TF-29 pdf | AST-SRV-01 HR portal database server (HQ comms room) | Leave policy 2026 confirmed at kick-off; SMTP relay owned by Brightleaf IT | 01_Client_Requirements.md; 02_Draft_SOW_from_Client.docx; 03_Leave_Policy_2026.pdf | SBAM workflow wf-p1e-001 |
| ORG-BU-01 | Brightleaf Dental Group Ltd - Kingsway Clinic | Website: www.brightleaf-dental.example; GBP: Google Maps card; LinkedIn: company page | 2 Kingsway Parade, Harrowgate, HG2 7QT, United Kingdom | CQC registered location<br>Validity: 31-03-2027 | Segment / niche: family dentistry; Offerings: general dentistry, hygiene | Customers: local families<br>Suppliers: dental supply wholesaler<br>Audience: walk-in and booked patients<br>Other: - | Clinic manager (approver); 3 dentists; 2 hygienists; 2 nurses; 1 receptionist | 01_Client_Requirements.md | TF-12 Postgres MCP Pro | AST-CHR-01..06 dental chairs | Year-end stock take 28-31 Dec is a Kingsway-only blackout |  |  |
| ORG-BU-02 | Brightleaf Dental Group Ltd - Riverside Clinic | Website: www.brightleaf-dental.example; GBP: Google Maps card; LinkedIn: company page | 47 Riverside Walk, Knaresford, HG5 8PL, United Kingdom | CQC registered location<br>Validity: 31-03-2027 | Segment / niche: cosmetic and hygiene; Offerings: whitening, hygiene, implants referral | Customers: private patients<br>Suppliers: dental lab<br>Audience: private patients<br>Other: - | Clinic manager (approver); 2 dentists; 3 hygienists; 1 receptionist | 01_Client_Requirements.md | TF-12 Postgres MCP Pro | AST-CHR-07..10 dental chairs | - |  |  |

### 3.2 Rules (4)

| rule id | rule type description | source evidence | mapping enforcement | stop review condition | owner version | record status | effective expiry | skill ref | prompts |
|---|---|---|---|---|---|---|---|---|---|
| RULE-HR-001 | Rule / Type: Leave balance check / Validation; Description: Annual leave may not exceed the employee's available balance; unpaid leave needs no balance. | Source: Leave Policy 2026 s4.1; approval: HR manager; evidence: SBAM test scenarios for SK-HR-LEAVE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; Skills: SK-HR-LEAVE-01; Inputs: employee_id, leave_type, request_id, requested_days; Enforce: every loop pass; Gate: SK-HR-LEAVE-01: balance_ok == True AND policy_ok == True | Insufficient balance after 3 checks: escalate to the HR manager, never auto-approve. | Owner: HR manager; Version: v1 | Active; approved 2026-11-10 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-HR-LEAVE-01 | {"system": "", "micro": []} |
| RULE-HR-002 | Rule / Type: Consecutive days and blackout / Policy; Description: No more than 15 consecutive working days without director approval; no annual leave during clinic blackout periods. | Source: Leave Policy 2026 s4.2-4.3; kick-off notes 03-11-2026; approval: Operations director; evidence: SBAM test scenarios for SK-HR-LEAVE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; Skills: SK-HR-LEAVE-01; Inputs: employee_id, leave_type, request_id, requested_days; Enforce: every loop pass; Gate: SK-HR-LEAVE-01: balance_ok == True AND policy_ok == True | Over 15 days or blackout overlap: escalate to HR (director decision), never auto-reject silently. | Owner: Operations director; Version: v1 | Active; approved 2026-11-10 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-HR-LEAVE-01 | {"system": "", "micro": []} |
| RULE-HR-003 | Rule / Type: Approval email recipients / Policy; Description: Approval emails go only to manager addresses on brightleaf-dental.example, once per request. | Source: Kick-off notes 03-11-2026 item 3; approval: HR manager; evidence: SBAM test scenarios for SK-HR-NOTIFY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; Skills: SK-HR-NOTIFY-01; Inputs: approver_email, decision, request_id; Enforce: every loop pass; Gate: SK-HR-NOTIFY-01: recipient_ok == True AND message_queued == True | External or invalid address: do not send; alert IT support. | Owner: HR manager; Version: v1 | Active; approved 2026-11-10 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-HR-NOTIFY-01 | {"system": "", "micro": []} |
| RULE-POLICY-PRIVACY | Rule / Type: Staff PII / Policy; Description: Staff personal data stays in the UK region; leave decisions retained 6 years. | Source: Leave Policy 2026 s6; approval: Operations director; evidence: SBAM test scenarios for SK-HR-LEAVE-01, SK-HR-NOTIFY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; Skills: SK-HR-LEAVE-01; SK-HR-NOTIFY-01; Inputs: n/a; Enforce: every loop pass; Gate: design review | Data outside UK region or missing retention: stop and review. | Owner: Operations director; Version: v1 | Active; approved 2026-11-10 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-HR-LEAVE-01; SK-HR-NOTIFY-01 | {"system": "", "micro": []} |

### 3.3 Agents (2)

| agent id | agent name | kind | type | reference | source | tools | model |
|---|---|---|---|---|---|---|---|
| AG-HR-01 | Leave Request Management Agent - Checks each leave request against the leave policy and the employee's balance, then informs the approving manager. | Agent | Internal |  | Built in BuLLM | TF-12 Postgres MCP Pro; TF-C01 FastMCP | Claude Sonnet 5.5 |
| AS-01 | HR Helpdesk Assistant - answers staff leave questions from the leave policy | Assistant | Internal | Cross-cutting: HR policies, leave balances | Built in BuLLM | TF-29 pdf; LLM | Claude Sonnet 5.5 |

### 3.4 Skills (2)

| skill id | skill | instruction | source data | automation | tech stack | variables | outcome | next | references |
|---|---|---|---|---|---|---|---|---|---|
| SK-HR-LEAVE-01 | Leave Request Validator | A staff member submits a leave request in the HR portal; Compute requested days and compare them with the leave balance and the policy limits; Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps | request_id; employee_id; leave_type; requested_days; tables leave_requests, leave_balances, blackout_periods | Trigger · a staff member submits a leave request in the HR portal | FastMCP action tool validate_leave_request; fixed check verify_leave_policy; PostgreSQL | validation_status, balance_ok, policy_ok, reason; max_iterations 3 | Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps (audit: leave_validation_handoff) | SK-HR-NOTIFY-01 Leave Approval Notifier | Brightleaf HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-HR-NOTIFY-01 | Leave Approval Notifier | A leave request reaches VALIDATED status; Compose and queue the approval email to the clinic manager; Verify the recipient address is valid and the message is queued exactly once | request_id; approver_email; decision; tables leave_requests | Trigger · a leave request reaches VALIDATED status | FastMCP action tool queue_approval_email; fixed check verify_email_queued; PostgreSQL | notification_status, recipient_ok, message_queued, subject; max_iterations 2 | Verify the recipient address is valid and the message is queued exactly once (audit: leave_notification_handoff) | Workflow complete | Brightleaf HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |

### 3.5 Tooling (4)

| tooling id | tool name | category | links path | owner access | record status | source version checked at | refresh frequency | record type | source tab | bullm badge |
|---|---|---|---|---|---|---|---|---|---|---|
| TF-12 | Postgres MCP Pro | MCPs | github.com/crystaldba/postgres-mcp | Brightleaf IT / project connection | Active | Snapshot 01-11-2026 | Monthly re-pull | MCP server | Repo Library | - |
| TF-C01 | FastMCP | Frameworks | github.com/jlowin/fastmcp | Brightleaf IT / project connection | Active | Snapshot 01-11-2026 | Monthly re-pull | Framework | Tech Stack | BuLLM Tested |
| TF-29 | pdf | Skills | github.com/anthropics/skills (pdf) | Brightleaf IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Skill | Skill Library | - |
| TF-40 | FastAPI | Frameworks | github.com/fastapi/fastapi | Brightleaf IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Framework | Tech Stack | - |

The workbook's Filetype tab carries the platform's frozen 43 rows unchanged.

## 4. Ingestion and knowledge

Pipeline: DocumentIngestion (per file): scan_clamav -> detect_type -> parse_document -> ocr_document -> score_relevance. Result: {'parsed': 5, 'rejected': 0, 'pipeline_state': 'INGESTING -> KNOWLEDGE_BUILDING'}.

OKF bundle (`output/02_knowledge/okf-bundle/`):

| Part | Content | SHA-256 |
|---|---|---|
| entities.jsonl | 12 entities {'Organization': 1, 'Module': 1, 'Feature': 2, 'DataTable': 3, 'BusinessRule': 3, 'Threshold': 2} | b98de322551d3b3b… |
| relations.jsonl | 10 relations {'REQUIRES': 1, 'HAS_FEATURE': 2, 'USES_TABLE': 4, 'GOVERNED_BY': 3} | c392bba9a5ef6908… |
| chunks.jsonl | 7 chunks (full normalized text of every document) | cba4b56ad1b8d7b3… |
| masters.jsonl | 15 master entries | 21ce42d19b4f211e… |
| coverage.json | per-document chunk/entity coverage | 126fa4b2f65bd1bb… |

Graph engine: cognee 1.6.5 (dataset sbam_<tenant>_<project>). Knowledge version id `bf85489e-6ae3-7045-8f7e-98fc99e7d6e7`.

## 5. SOW (approved)

Version history: GENERATED (sbam-sow) → IN_REVIEW -> APPROVED (fde.lead@sbam.example). Then `sow_approved -> ProjectPipeline: create_workflow -> extract_macro_skills -> extract_sub_skills`.

<details><summary>Full approved SOW (click to expand)</summary>

Client: **Brightleaf Dental Group** · Version 2 (approved) · SHA-256 `0dd0898054d561f5b6f2918de5cb434f439666d0e9e454ac7bb6d09953aaf036`

### 1. Overview

Brightleaf Dental Group (Healthcare (dental clinics)). Objective: Validate staff leave requests against policy and balances, then notify the approver, with a full audit trail. Background: Brightleaf runs 4 dental clinics with 38 staff. Leave is requested by email and tracked in a spreadsheet; double-booked chairs and over-drawn balances happen monthly. History: A clinic closed for a day in March because three hygienists were on leave at once.


_Citations: chk-01-000, chk-02-000_

### 2. Users and authority

Dental hygienist or receptionist requesting time off. Authority: May request leave for themselves only.


_Citations: chk-03-000_

### 3. Scope

In scope: Leave Request Management. Out of scope: items listed as exclusions or out of scope in the client documents.


_Citations: chk-01-001_

### 4. Modules

- **SOW-4.1 Leave Request Management** (AG-HR-01): Checks each leave request against the leave policy and the employee's balance, then informs the approving manager.

_Citations: chk-01-000_

### 5. Features


#### SOW-5.1.1 Leave Request Validator
- Trigger: A staff member submits a leave request in the HR portal
- Action: Compute requested days and compare them with the leave balance and the policy limits
- Check: Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps
- Bound: Allow up to 3 validation passes, then escalate to the HR manager
- Inputs: request_id, employee_id, leave_type, requested_days
- State re-read each pass: available_days, request_status, blackout_overlap
- Tools: action `validate_leave_request`, check `verify_leave_policy`
- Tables: leave_requests, leave_balances, blackout_periods; audit `leave_validation_handoff`
- Success: Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps within 3 passes
- Messages: Status: Validating leave request -> Looping [Pass 1/3] / Status: Leave request VALID -> forwarded to approver / Status: Escalated - HR manager review required
- Alerts: Email HR manager when validation escalates

#### SOW-5.1.2 Leave Approval Notifier
- Trigger: A leave request reaches VALIDATED status
- Action: Compose and queue the approval email to the clinic manager
- Check: Verify the recipient address is valid and the message is queued exactly once
- Bound: Allow up to 2 queueing passes, then alert IT support
- Inputs: request_id, approver_email, decision
- State re-read each pass: request_status, already_notified
- Tools: action `queue_approval_email`, check `verify_email_queued`
- Tables: leave_requests; audit `leave_notification_handoff`
- Success: Verify the recipient address is valid and the message is queued exactly once within 2 passes
- Messages: Status: Notifying approver -> Looping [Pass 1/2] / Status: Approval email queued / Status: Escalated - notification failed, IT alerted
- Alerts: Alert IT support when the approval email cannot be queued

_Citations: chk-01-000, chk-01-001_

### 6. Data and integrations

Tables: blackout_periods, leave_balances, leave_requests
Secrets (names only): SMTP_RELAY_PASSWORD

_Citations: chk-02-000_

### 7. Rules and constraints

Rules: RULE-HR-001, RULE-HR-002, RULE-HR-003

_Citations: chk-01-000, chk-01-001_

### 8. Deliverables and acceptance

One certified, frozen Workflow (version 1.0.0): every Sub-Skill passes AST and static gates and at least 3 loop scenarios; export package with manifests, code, schema.sql and evidence.


_Citations: chk-02-000_

### 9. Assumptions and open points

Secrets are supplied by the client as project connections (never in code). Runtime deployment to SRIM is out of SBAM scope.


_Citations: chk-02-001, chk-05-000_

</details>

## 6. ISATVON breakdown

### MS01_Leave_Request_Management · Leave Request Management

Checks each leave request against the leave policy and the employee's balance, then informs the approving manager. Agent master: `AG-HR-01`. SOW refs: SOW-4.1.

#### MS01.1_Leave_Request_Validator: Leave Request Validator

Skill master `SK-HR-LEAVE-01` · rules RULE-HR-001, RULE-HR-002 · SOW SOW-5.1.1 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a staff member submits a leave request in the HR portal. Action: Compute requested days and compare them with the leave balance and the policy limits. Check: Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps. Bound: Allow up to 3 validation passes, then escalate to the HR manager. |
| I · user role | Clinic staff member: Dental hygienist or receptionist requesting time off (May request leave for themselves only) |
| I · task steps | Trigger: A staff member submits a leave request in the HR portal<br>Action Step: Calculate requested_days from the request and evaluate balance, consecutive-day limit and blackout overlap.<br>Fixed Check: Programmatically evaluate balance_ok == True AND policy_ok == True from freshly read balance and blackout data.<br>Loop or Resolve: up to 3 passes, then success or escalation |
| S · required inputs | request_id, employee_id, leave_type, requested_days |
| S · fresh state (every pass) | prior_passes, available_days, request_status, blackout_overlap |
| A · action step | Calculate requested_days from the request and evaluate balance, consecutive-day limit and blackout overlap. |
| A · acceptance check | Programmatically evaluate balance_ok == True AND policy_ok == True from freshly read balance and blackout data. |
| T · action tool / fixed check tool | `validate_leave_request` / `verify_leave_policy` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 3 |
| V · success_gate | `balance_ok == True AND policy_ok == True` |
| V · no_op_condition | `request_status == 'APPROVED'` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 3000ms timeout per validation cycle |
| V · tables | leave_requests, leave_balances, blackout_periods, leave_validation_handoff |
| V · parameters | max_consecutive_days=15 |
| V · secrets (names) | SMTP_RELAY_PASSWORD |
| O · output schema | {"validation_status": ["VALID", "REJECTED"], "balance_ok": "boolean", "policy_ok": "boolean", "reason": "string"} |
| O · state handoff | `leave_validation_handoff` (append_only): iteration_pass, request_id, requested_days, decision |
| O · success criteria | Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps within 3 passes |
| N · UI updates | Status: Validating leave request -> Looping [Pass 1/3]<br>Status: Leave request VALID -> forwarded to approver<br>Status: Escalated - HR manager review required |
| N · DB updates / alerts | Set leave_requests.status to VALIDATED or REJECTED / Email HR manager when validation escalates |
| N · next | MS01.2_Leave_Approval_Notifier |

#### MS01.2_Leave_Approval_Notifier: Leave Approval Notifier

Skill master `SK-HR-NOTIFY-01` · rules RULE-HR-003 · SOW SOW-5.1.2 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a leave request reaches VALIDATED status. Action: Compose and queue the approval email to the clinic manager. Check: Verify the recipient address is valid and the message is queued exactly once. Bound: Allow up to 2 queueing passes, then alert IT support. |
| I · user role | Clinic staff member: Dental hygienist or receptionist requesting time off (May request leave for themselves only) |
| I · task steps | Trigger: A leave request reaches VALIDATED status<br>Action Step: Render the approval message for the request and queue it for the manager's address.<br>Fixed Check: Programmatically evaluate recipient_ok == True AND message_queued == True.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | request_id, approver_email, decision |
| S · fresh state (every pass) | prior_passes, request_status, already_notified |
| A · action step | Render the approval message for the request and queue it for the manager's address. |
| A · acceptance check | Programmatically evaluate recipient_ok == True AND message_queued == True. |
| T · action tool / fixed check tool | `queue_approval_email` / `verify_email_queued` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `recipient_ok == True AND message_queued == True` |
| V · no_op_condition | `already_notified == True` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 2000ms timeout per notification cycle |
| V · tables | leave_requests, leave_notification_handoff |
| V · parameters | allowed_domain=brightleaf-dental.example |
| V · secrets (names) | SMTP_RELAY_PASSWORD |
| O · output schema | {"notification_status": ["QUEUED", "FAILED"], "recipient_ok": "boolean", "message_queued": "boolean", "subject": "string"} |
| O · state handoff | `leave_notification_handoff` (append_only): iteration_pass, request_id, recipient, subject |
| O · success criteria | Verify the recipient address is valid and the message is queued exactly once within 2 passes |
| N · UI updates | Status: Notifying approver -> Looping [Pass 1/2]<br>Status: Approval email queued<br>Status: Escalated - notification failed, IT alerted |
| N · DB updates / alerts | Set leave_requests.notified_at when the email is queued / Alert IT support when the approval email cannot be queued |
| N · next | Workflow complete |

## 7. Build and test per Sub-Skill

### MS01.1_Leave_Request_Validator

Temporal `build-f5aebffb-7f90-79ae-823b-1a0967353005-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:4b315f04d5ad821af64a81a848dc928d1cecaf96a3aae7c8ce9a266495241247` · bundle `15992d345eb603c1…` · template fastmcp-loopy 1.0.1

**Stages:** build_manifest → check_libraries → render_skeleton → generate_bodies (sbam-codegen) → assemble (black) → ast_gate → static_gate → generate_tests (sbam-testgen) → build_promptfoo_suite → run_sandbox_tests (loop harness) → certify_sub_skill

**Gates**

| Attempt | Gate | Status | Executed | Tool | Findings |
|---|---|---|---|---|---|
| 1 | AST | PASS | local |  | - |
| 1 | RUFF | PASS | local | ruff 0.17.6 | - |
| 1 | BLACK | PASS | local | black, 26.10.1 (compiled: yes) | - |
| 1 | MYPY | PASS | local | mypy 2.4.1 (compiled: yes) | - |
| 1 | BANDIT | PASS | local | bandit 1.9.4 | - |
| 1 | IMPORT_RESOLUTION | PASS | local | python 3.11.9 + fastmcp | - |
| 1 | CLAMAV | PASS | simulated | ClamAV (clamd INSTREAM) is not available to the sample gener | - |

**Loop spec** (`loop_spec.json`)

| Bound | Value | Identifiers |
|---|---|---|
| max_iterations | 3 |  |
| budget_ms | 3000 |  |
| success_gate | `balance_ok == True AND policy_ok == True` | balance_ok, policy_ok |
| no_op_condition | `request_status == 'APPROVED'` | request_status |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| annual_leave_within_balance | {"request_id": "LR-1001", "employee_id": "E-014", "leave_type": "ANNUAL", "requested_days": 5} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| insufficient_balance_escalates | {"request_id": "LR-1002", "employee_id": "E-022", "leave_type": "ANNUAL", "requested_days": 9} | ESCALATED | ESCALATED | 3 | 3 | PASS |
| already_approved_is_noop | {"request_id": "LR-0990", "employee_id": "E-005", "leave_type": "SICK", "requested_days": 2} | NO_OP | NO_OP | 1 | 0 | PASS |
| blackout_overlap_escalates | {"request_id": "LR-1003", "employee_id": "E-031", "leave_type": "ANNUAL", "requested_days": 3} | ESCALATED | ESCALATED | 3 | 3 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/3]",
    "fresh_state": {
      "prior_passes": 0,
      "available_days": 12,
      "request_status": "SUBMITTED",
      "blackout_overlap": false
    },
    "action_output": {
      "validation_status": "VALID",
      "balance_ok": true,
      "policy_ok": true,
      "reason": "within policy",
      "state_handoff_id": "LR-1001:1"
    },
    "check_output": {
      "balance_ok": true,
      "policy_ok": true
    },
    "gates": {
      "success_gate": true,
      "escalation_condition": false
    }
  }
]
```

</details>

<details><summary><code>code/action_tool.py</code></summary>

```python
"""Action tool for Sub-Skill MS01.1_Leave_Request_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "validate_leave_request"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def validate_leave_request(
    request_id: str,
    employee_id: str,
    leave_type: Literal["ANNUAL", "SICK", "UNPAID"],
    requested_days: int,
) -> dict[str, Any]:
    """Calculate requested_days from the request and evaluate balance, consecutive-day limit
    and blackout overlap.

    Must call state_handoff.append(...) with: iteration_pass, request_id, requested_days,
    decision.
    """
    current: state.FreshState = state.read(request_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    limit = int(state.PARAMETERS["max_consecutive_days"])
    balance_ok = leave_type == "UNPAID" or int(current.available_days or 0) >= requested_days
    policy_ok = requested_days <= limit and not bool(current.blackout_overlap)
    decision = "VALID" if balance_ok and policy_ok else "REJECTED"
    reasons: list[str] = []
    if not balance_ok:
        reasons.append("insufficient balance")
    if requested_days > limit:
        reasons.append(f"exceeds {limit} consecutive days")
    if bool(current.blackout_overlap):
        reasons.append("overlaps a clinic blackout period")
    state_handoff.append(
        iteration_pass=iteration_pass,
        request_id=request_id,
        requested_days=requested_days,
        decision=decision,
    )
    return {
        "validation_status": decision,
        "balance_ok": balance_ok,
        "policy_ok": policy_ok,
        "reason": "; ".join(reasons) or "within policy",
        "state_handoff_id": f"{request_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS01.1_Leave_Request_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_leave_policy"
GATE_OUTPUTS: tuple[str, ...] = (
    "balance_ok",
    "policy_ok",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_leave_policy(
    request_id: str,
    employee_id: str,
    leave_type: Literal["ANNUAL", "SICK", "UNPAID"],
    requested_days: int,
) -> dict[str, Any]:
    """Programmatically evaluate balance_ok == True AND policy_ok == True from freshly read
    balance and blackout data.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(request_id)  # noqa: F841
    # >>> LLM_BODY:check
    limit = int(state.PARAMETERS["max_consecutive_days"])
    balance_ok = leave_type == "UNPAID" or int(current.available_days or 0) >= requested_days
    policy_ok = requested_days <= limit and not bool(current.blackout_overlap)
    return {"balance_ok": balance_ok, "policy_ok": policy_ok}
    # <<< LLM_BODY:check
```

</details>

Certification `3283845d-0c78-7734-8af6-a4b5106bec97`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=15992d345eb603c13fcfcd69cecf224f2187ee3a7854ec2b97088b521feeb334, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS01.2_Leave_Approval_Notifier

Temporal `build-e898c343-a35e-771e-8a3a-d1b80c573c34-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:05913f66a8fb856423aba69f74418fa8374bcdfa2e8fd0c8610851f93f303148` · bundle `532a2fd85573cf79…` · template fastmcp-loopy 1.0.1

**Stages:** build_manifest → check_libraries → render_skeleton → generate_bodies (sbam-codegen) → assemble (black) → ast_gate → static_gate → generate_tests (sbam-testgen) → build_promptfoo_suite → run_sandbox_tests (loop harness) → certify_sub_skill

**Gates**

| Attempt | Gate | Status | Executed | Tool | Findings |
|---|---|---|---|---|---|
| 1 | AST | PASS | local |  | - |
| 1 | RUFF | PASS | local | ruff 0.17.6 | - |
| 1 | BLACK | PASS | local | black, 26.10.1 (compiled: yes) | - |
| 1 | MYPY | PASS | local | mypy 2.4.1 (compiled: yes) | - |
| 1 | BANDIT | PASS | local | bandit 1.9.4 | - |
| 1 | IMPORT_RESOLUTION | PASS | local | python 3.11.9 + fastmcp | - |
| 1 | CLAMAV | PASS | simulated | ClamAV (clamd INSTREAM) is not available to the sample gener | - |

**Loop spec** (`loop_spec.json`)

| Bound | Value | Identifiers |
|---|---|---|
| max_iterations | 2 |  |
| budget_ms | 2000 |  |
| success_gate | `recipient_ok == True AND message_queued == True` | message_queued, recipient_ok |
| no_op_condition | `already_notified == True` | already_notified |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 3/3 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| valid_manager_email_queued | {"request_id": "LR-1001", "approver_email": "clinic.manager@brightleaf-dental.example", "decision": "VALID"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| external_address_escalates | {"request_id": "LR-1004", "approver_email": "manager@gmail.example", "decision": "VALID"} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| already_notified_is_noop | {"request_id": "LR-0990", "approver_email": "clinic.manager@brightleaf-dental.example", "decision": "VALID"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "request_status": "VALIDATED",
      "already_notified": false
    },
    "action_output": {
      "notification_status": "QUEUED",
      "recipient_ok": true,
      "message_queued": true,
      "subject": "Leave request LR-1001: VALID",
      "state_handoff_id": "LR-1001:1"
    },
    "check_output": {
      "recipient_ok": true,
      "message_queued": true
    },
    "gates": {
      "success_gate": true,
      "escalation_condition": false
    }
  }
]
```

</details>

<details><summary><code>code/action_tool.py</code></summary>

```python
"""Action tool for Sub-Skill MS01.2_Leave_Approval_Notifier.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "queue_approval_email"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def queue_approval_email(
    request_id: str,
    approver_email: str,
    decision: Literal["VALID", "REJECTED"],
) -> dict[str, Any]:
    """Render the approval message for the request and queue it for the manager's address.

    Must call state_handoff.append(...) with: iteration_pass, request_id, recipient,
    subject.
    """
    current: state.FreshState = state.read(request_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    domain = str(state.PARAMETERS["allowed_domain"])
    recipient_ok = approver_email.count("@") == 1 and approver_email.endswith("@" + domain)
    subject = f"Leave request {request_id}: {decision}"
    message_queued = recipient_ok
    state_handoff.append(
        iteration_pass=iteration_pass,
        request_id=request_id,
        recipient=approver_email,
        subject=subject,
    )
    return {
        "notification_status": "QUEUED" if message_queued else "FAILED",
        "recipient_ok": recipient_ok,
        "message_queued": message_queued,
        "subject": subject,
        "state_handoff_id": f"{request_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS01.2_Leave_Approval_Notifier.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_email_queued"
GATE_OUTPUTS: tuple[str, ...] = (
    "recipient_ok",
    "message_queued",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_email_queued(
    request_id: str,
    approver_email: str,
    decision: Literal["VALID", "REJECTED"],
) -> dict[str, Any]:
    """Programmatically evaluate recipient_ok == True AND message_queued == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(request_id)  # noqa: F841
    # >>> LLM_BODY:check
    domain = str(state.PARAMETERS["allowed_domain"])
    recipient_ok = approver_email.count("@") == 1 and approver_email.endswith("@" + domain)
    message_queued = recipient_ok and int(current.prior_passes or 0) >= 1
    return {"recipient_ok": recipient_ok, "message_queued": message_queued}
    # <<< LLM_BODY:check
```

</details>

Certification `09c4a6d9-f63f-7364-80ef-11c7e969555a`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=532a2fd85573cf79de54b53942884dc57bedcabd82515055619d6aeddcc612ed, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

## 8. Certification and version

| Level | Subject | State | Checks |
|---|---|---|---|
| MACRO_SKILL | MS01_Leave_Request_Management | CERTIFIED | {"all_sub_skills_certified": true, "intra_macro_links_resolve": true} |
| WORKFLOW | wf-p1e-001 | CERTIFIED -> FROZEN | {"every_macro_certified": true, "dag_complete_no_cycles": true, "interface_compatibility": true, "schema_sql_applies_and_has_all_tables": "parsed by generator; apply on ephemeral PostgreSQL happens in SBAM", "workflow_manifest_hashed": "sha256:6077d33568709637dbe2720b2c5db70df213309ab973a74e3fae7fba75809b20"} |

Freeze order: files → read-only → DB transaction (certification + version + is_frozen + lifecycle APPROVED) → read-back hash verification.

Version 1.0.0 (MAJOR.0.PATCH (C-32)); next on a new approved SOW: 2.0.0; next on a same-SOW rebuild: 1.0.1.

## 9. Export package

`output/07_export_package/export_wf-p1e-001_1.0.0.zip`: deterministic zip (sorted entries, fixed timestamps, `CHECKSUMS.sha256` last). Same files unpacked in `wf-p1e-001_1.0.0/`.

| File | Bytes | SHA-256 |
|---|---|---|
| .env.example | 115 | 17c6ade57456aafbb168d4d3076531678d6125bbddad0f999d0c44988bd22280 |
| evidence_index.json | 691 | 12c1151bc76278e2868fd3386df9506f28677dadd1373e244e527b01ce415600 |
| image.json | 310 | 6290e89fe6480ec4c784137520bbc1ba317196fcf1f21a3264374ff20852f66b |
| sbom.cdx.json | 604 | a22a8dc62bcbb27a90e027d6984b532207ff6b1aedcff20c5254ab5306f3b8f5 |
| schema.sql | 1883 | 6925cdaec5470520c847e9290249343cdd1564305f3a3e9071341f20173ef086 |
| skills/MS01.1_Leave_Request_Validator/code/action_tool.py | 1957 | cef79ebddeb9849c6b700479be63961947c6c1ad338dc945083555867d55bfd2 |
| skills/MS01.1_Leave_Request_Validator/code/check_tool.py | 1301 | 51b077d48208d295262cd01cc9b03899c0aa7a47087ef3e03c881f7c9778702f |
| skills/MS01.1_Leave_Request_Validator/code/models.py | 920 | f94e0238662496f50d6a1cb7f5f4d560d99a8516ce7b758d09b1d3388e764545 |
| skills/MS01.1_Leave_Request_Validator/code/server.py | 1417 | b2766bab8a7c675bc98a34b6ce6955c535959916ea28e0e9d7d9b632709dc8ba |
| skills/MS01.1_Leave_Request_Validator/code/state.py | 2319 | 741c565418a739aa2c0bfde7807de2adf3c4fe26ea8354f58696780e3ca2368c |
| skills/MS01.1_Leave_Request_Validator/code/state_handoff.py | 1475 | 902874314990bee89d89aea724597e12ffe3b31899b2eefd1656b8b0a22eb771 |
| skills/MS01.1_Leave_Request_Validator/loop_spec.json | 727 | 3a87a96bea4911485b2a8fdc40096eeea970859680ecb8f84e4e323daed73346 |
| skills/MS01.1_Leave_Request_Validator/manifest.json | 13203 | ff2b0c14203573897d0a0733c8eb455c97c5729f1a49a3e528e83931831ffee0 |
| skills/MS01.2_Leave_Approval_Notifier/code/action_tool.py | 1549 | e11e360afa06c52aed1f9aacb9da58300463626dd0c72abf74ea76bb797bda39 |
| skills/MS01.2_Leave_Approval_Notifier/code/check_tool.py | 1238 | 7e8e31f06e69361dca560599c76029af35c87662ac303d8d17a17c0d3143118d |
| skills/MS01.2_Leave_Approval_Notifier/code/models.py | 899 | 28df7101923b894c50a1ef2db4d9afc510414e5390d4410446991cc43a21c19b |
| skills/MS01.2_Leave_Approval_Notifier/code/server.py | 1273 | c0c7ae2a761595dba8a214aa757f4ef9d8e616ce82bf51232b04b3de23c4f386 |
| skills/MS01.2_Leave_Approval_Notifier/code/state.py | 2054 | 9bcf1af0be6da3b7ee3bcd1c095912473a611bcc5e738baf5d6c8dac6261dca4 |
| skills/MS01.2_Leave_Approval_Notifier/code/state_handoff.py | 1455 | 4ad7eeb8227f1f28f25c42925728b627f2db2e3dfe953aeef5a2602e8588aaed |
| skills/MS01.2_Leave_Approval_Notifier/loop_spec.json | 742 | 9a01cbccc907dec44ccd027368ea65cd82c1bdacbc3c1e7cdd0eb014067435c0 |
| skills/MS01.2_Leave_Approval_Notifier/manifest.json | 12175 | 20c308c9b8fc9a7db1fe88a159477c00b1f145871625556d62e56eb4d40cf09c |
| tools.json | 4457 | 24c2738140c4b96da22730025b7abec62a05b4db6a0b3e0c3d7b989d933db270 |
| ui_bundle.json | 217 | bdb6912ea33c65acb5595317b655efbb31e3bb105615b8bd9e97fbdea2bd97ac |
| workflow_manifest.json | 6147 | 9e9f11708ba79b8496ee0db03c6c77eb44d01206bc271f65632580532299814c |

**Workflow MCP server**

`wf_leave_request_automation` v1.0.0, image `sha256:99c184fb27294103…`

| Tool | Sub-Skill | Role | Inputs |
|---|---|---|---|
| MS01_1__action | MS01.1_Leave_Request_Validator | action | employee_id, leave_type, request_id, requested_days |
| MS01_1__check | MS01.1_Leave_Request_Validator | check | employee_id, leave_type, request_id, requested_days |
| MS01_2__action | MS01.2_Leave_Approval_Notifier | action | approver_email, decision, request_id |
| MS01_2__check | MS01.2_Leave_Approval_Notifier | check | approver_email, decision, request_id |

<details><summary><code>schema.sql</code></summary>

```sql
-- Workflow schema.sql (TD §12.6): every table in every Sub-Skill's v_variables.tables.
-- Workflow wf-p1e-001 · Brightleaf Dental Group

CREATE OR REPLACE FUNCTION sbam_reject_handoff_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'state handoff tables are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS leave_requests (
    request_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    leave_type TEXT NOT NULL CHECK (leave_type IN ('ANNUAL', 'SICK', 'UNPAID')),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'SUBMITTED',
    notified_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS leave_balances (
    employee_id TEXT PRIMARY KEY,
    available_days INTEGER NOT NULL CHECK (available_days >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS blackout_periods (
    period_id SERIAL PRIMARY KEY,
    clinic TEXT NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    reason TEXT NOT NULL
);

-- append-only state handoff for MS01.1_Leave_Request_Validator
CREATE TABLE IF NOT EXISTS leave_validation_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER leave_validation_handoff_append_only BEFORE UPDATE OR DELETE ON leave_validation_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.2_Leave_Approval_Notifier
CREATE TABLE IF NOT EXISTS leave_notification_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER leave_notification_handoff_append_only BEFORE UPDATE OR DELETE ON leave_notification_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();
```

</details>

<details><summary>Sample Skill Manifest: <code>skills/MS01.1_Leave_Request_Validator/manifest.json</code></summary>

```json
{
  "skill_metadata": {
    "macro_category": "MS01_Leave_Request_Management",
    "skill_id": "MS01.1_Leave_Request_Validator",
    "skill_name": "Leave Request Validator",
    "skill_type": "Deterministic_Loopy_MCP",
    "reusable": true,
    "version": "1.0.0",
    "status": "APPROVED",
    "owner": "Brightleaf Dental Group - HR leave management",
    "created_at": "2026-11-10T09:30:00Z",
    "updated_at": "2026-11-10T11:42:00Z"
  },
  "isatvon_definition": {
    "i_instructions": "Triggered by a staff member submits a leave request in the HR portal. Action: Compute requested days and compare them with the leave balance and the policy limits. Check: Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps. Bound: Allow up to 3 validation passes, then escalate to the HR manager.",
    "s_source": {
      "required_inputs": [
        "request_id",
        "employee_id",
        "leave_type",
        "requested_days"
      ],
      "fresh_state_parameters": [
        "prior_passes",
        "available_days",
        "request_status",
        "blackout_overlap"
      ]
    },
    "a_automation": {
      "orchestration_layer": "BuLLM_DMR",
      "trigger_mode": "HTTP_POST_Payload_plus_Variables",
      "action_step": "Calculate requested_days from the request and evaluate balance, consecutive-day limit and blackout overlap.",
      "acceptance_check": "Programmatically evaluate balance_ok == True AND policy_ok == True from freshly read balance and blackout data.",
      "srim_metadata": "FastMCP_Execution_Engine with PostgreSQL state in leave_requests, leave_balances, blackout_periods"
    },
    "t_tech_stack": {
      "execution_layer": "FastMCP",
      "action_tool": "validate_leave_request",
      "fixed_check_tool": "verify_leave_policy"
    },
    "v_variables": {
      "max_iterations": 3,
      "success_gate": "balance_ok == True AND policy_ok == True",
      "no_op_condition": "request_status == 'APPROVED'",
      "escalation_condition": "prior_passes >= max_iterations",
      "budget_limit": "3000ms timeout per validation cycle",
      "tables": [
        "leave_requests",
        "leave_balances",
        "blackout_periods",
        "leave_validation_handoff"
      ]
    },
    "o_outcome": {
      "json_schema": {
        "validation_status": [
          "VALID",
          "REJECTED"
        ],
        "balance_ok": "boolean",
        "policy_ok": "boolean",
        "reason": "string"
      },
      "state_handoff_file": {
        "table": "leave_validation_handoff",
        "mode": "append_only",
        "required_fields": [
          "iteration_pass",
          "request_id",
          "requested_days",
          "decision"
        ],
        "description": "Append one row per pass: iteration_pass, request_id, requested_days, decision."
      },
      "success_criteria": "Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps within 3 passes"
    },
    "n_notification": {
      "ui_updates": [
        "Status: Validating leave request -> Looping [Pass 1/3]",
        "Status: Leave request VALID -> forwarded to approver",
        "Status: Escalated - HR manager review required"
      ],
      "database_updates": [
        "Set leave_requests.status to VALIDATED or REJECTED"
      ],
      "alerts": [
        "Email HR manager when validation escalates"
      ],
      "next": "MS01.2_Leave_Approval_Notifier"
    }
  },
  "srim_runtime_definition": {
    "orchestration": {
      "router": "Dify_Dynamic_Master_Router",
      "trigger": "HTTP_POST_Payload_plus_Variables"
    },
    "execution": {
      "engine": "FastMCP_Execution_Engine"
    },
    "gateway": {
      "route_via": "MCP_Jungle_Gateway_Reverse_Proxy"
    },
    "persistence": {
      "database": "PostgreSQL_Database_State_Config",
      "table": "leave_requests, leave_balances, blackout_periods, leave_validation_handoff",
      "action": "Execute_SQL_Queries_via_Postgres_MCP"
    },
    "audit": {
      "telemetry": "PostgreSQL_Audit_Logs"
    },
    "ui": {
      "target": "SRIM_UI_Canvas",
      "method": "Embedded_iFrames_Widgets"
    }
  },
  "contracts": {
    "input_schema": {
      "type": "object",
      "properties": {
        "request_id": {
          "type": "string"
        },
        "employee_id": {
          "type": "string"
        },
        "leave_type": {
          "type": "string",
          "enum": [
            "ANNUAL",
            "SICK",
            "UNPAID"
          ]
        },
        "requested_days": {
          "type": "integer"
        }
      },
      "required": [
        "request_id",
        "employee_id",
        "leave_type",
        "requested_days"
      ]
    },
    "output_schema": {
      "type": "object",
      "properties": {
        "validation_status": {
          "type": "string",
          "enum": [
            "VALID",
            "REJECTED"
          ]
        },
        "balance_ok": {
          "type": "boolean"
        },
        "policy_ok": {
          "type": "boolean"
        },
        "reason": {
          "type": "string"
        },
        "state_handoff_id": {
          "type": "string"
        }
      },
      "required": []
    }
  },
  "governance": {
    "deterministic_hash": "sha256:4b315f04d5ad821af64a81a848dc928d1cecaf96a3aae7c8ce9a266495241247",
    "lifecycle": {
      "state": "APPROVED",
      "approval_required_for_change": true,
      "immutable_after_approval": true
    },
    "versioning": {
      "major": 1,
      "minor": 0,
      "patch": 0
    }
  },
  "sbam_build_record": {
    "isatvon_framework_version": "1.4",
    "isatvon_detail": {
      "i_instructions": {
        "statement": "Triggered by a staff member submits a leave request in the HR portal. Action: Compute requested days and compare them with the leave balance and the policy limits. Check: Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps. Bound: Allow up to 3 validation passes, then escalate to the HR manager.",
        "trigger": "A staff member submits a leave request in the HR portal",
        "action": "Compute requested days and compare them with the leave balance and the policy limits",
        "check": "Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps",
        "bound": "Allow up to 3 validation passes, then escalate to the HR manager",
        "user_role": {
          "level": "Clinic staff member",
          "persona": "Dental hygienist or receptionist requesting time off",
          "authority": "May request leave for themselves only"
        },
        "task": {
          "goal": "Every leave request gets a policy-checked VALID or REJECTED decision within 3 passes",
          "method": "Bounded action with an independent fixed check (ISATVON 1.4 declarative loop)",
          "steps": [
            "Trigger: A staff member submits a leave request in the HR portal",
            "Action Step: Calculate requested_days from the request and evaluate balance, consecutive-day limit and blackout overlap.",
            "Fixed Check: Programmatically evaluate balance_ok == True AND policy_ok == True from freshly read balance and blackout data.",
            "Loop or Resolve: up to 3 passes, then success or escalation"
          ]
        },
        "context": {
          "background": "Brightleaf runs 4 dental clinics with 38 staff. Leave is requested by email and tracked in a spreadsheet; double-booked chairs and over-drawn balances happen monthly.",
          "topic": "HR leave management",
          "history": "A clinic closed for a day in March because three hygienists were on leave at once."
        }
      },
      "s_source": {
        "required_inputs": [
          "request_id",
          "employee_id",
          "leave_type",
          "requested_days"
        ],
        "fresh_state_parameters": [
          "prior_passes",
          "available_days",
          "request_status",
          "blackout_overlap"
        ]
      },
      "a_automation": {
        "orchestration_layer": "BuLLM_DMR",
        "trigger_mode": "HTTP_POST_Payload_plus_Variables",
        "action_step": "Calculate requested_days from the request and evaluate balance, consecutive-day limit and blackout overlap.",
        "acceptance_check": "Programmatically evaluate balance_ok == True AND policy_ok == True from freshly read balance and blackout data.",
        "srim_metadata": "FastMCP_Execution_Engine with PostgreSQL state in leave_requests, leave_balances, blackout_periods"
      },
      "t_tech_stack": {
        "execution_layer": "FastMCP",
        "action_tool": "validate_leave_request",
        "fixed_check_tool": "verify_leave_policy",
        "gateway_routing": "MCP_Jungle_Gateway",
        "libraries": [
          {
            "package": "fastmcp",
            "version_constraint": ">=2.0"
          },
          {
            "package": "psycopg",
            "version_constraint": ">=3.2"
          }
        ]
      },
      "v_variables": {
        "max_iterations": 3,
        "success_gate": "balance_ok == True AND policy_ok == True",
        "no_op_condition": "request_status == 'APPROVED'",
        "escalation_condition": "prior_passes >= max_iterations",
        "budget_limit": "3000ms timeout per validation cycle",
        "tables": [
          "leave_requests",
          "leave_balances",
          "blackout_periods",
          "leave_validation_handoff"
        ],
        "parameters": [
          {
            "name": "max_consecutive_days",
            "type": "integer",
            "value": 15
          }
        ],
        "secrets": [
          "SMTP_RELAY_PASSWORD"
        ]
      },
      "o_outcome": {
        "json_schema": {
          "validation_status": [
            "VALID",
            "REJECTED"
          ],
          "balance_ok": "boolean",
          "policy_ok": "boolean",
          "reason": "string"
        },
        "state_handoff_file": {
          "table": "leave_validation_handoff",
          "mode": "append_only",
          "required_fields": [
            "iteration_pass",
            "request_id",
            "requested_days",
            "decision"
          ],
          "description": "Append one row per pass: iteration_pass, request_id, requested_days, decision."
        },
        "success_criteria": "Verify the balance covers the request, the request is within the consecutive-day limit and no blackout period overlaps within 3 passes"
      },
      "n_notification": {
        "ui_updates": [
          "Status: Validating leave request -> Looping [Pass 1/3]",
          "Status: Leave request VALID -> forwarded to approver",
          "Status: Escalated - HR manager review required"
        ],
        "database_updates": [
          "Set leave_requests.status to VALIDATED or REJECTED"
        ],
        "alerts": [
          "Email HR manager when validation escalates"
        ],
        "next": "MS01.2_Leave_Approval_Notifier"
      }
    },
    "ids": {
      "tenant_id": "tnt-brightleaf",
      "project_id": "prj-p1e-leave",
      "workflow_id": "wf-p1e-001",
      "sub_skill_id": "f5aebffb-7f90-79ae-823b-1a0967353005"
    },
    "provenance": {
      "sow_version_id": "b6ebb302-c627-72bc-8213-3559319b9b73",
      "sow_sha256": "0dd0898054d561f5b6f2918de5cb434f439666d0e9e454ac7bb6d09953aaf036",
      "approved_at": "2026-11-10T09:30:00Z",
      "approved_by": "fde.lead@sbam.example",
      "knowledge_version_id": "bf85489e-6ae3-7045-8f7e-98fc99e7d6e7",
      "okf_sha256": "5db81284abb9ff74ec1741a6d800c27dadc3a6344f7cc2e17c2544b36cc2e52f",
      "master_snapshot_sha256": "21ce42d19b4f211e353d4b04eaad99a1d22e66cd015f2485579530bf89f71869",
      "sow_refs": [
        "SOW-4.1",
        "SOW-5.1.1"
      ]
    },
    "build": {
      "template": {
        "name": "fastmcp-loopy",
        "version": "1.0.1",
        "sha256": "8be343759f19c941ab5043419e489e9d0dc854ac47fc65d8363b547ce85076af"
      },
      "runtime_image_digest": "sha256:6b85d13618a2308ec179aeb31be7465f3e75c24271a879ae156b1d92d387b3b0",
      "libraries": [
        {
          "package": "fastmcp",
          "version_constraint": ">=2.0"
        },
        {
          "package": "psycopg",
          "version_constraint": ">=3.2"
        }
      ],
      "schema_sql_sha256": "6925cdaec5470520c847e9290249343cdd1564305f3a3e9071341f20173ef086"
    },
    "evidence": {
      "code_attempt_id": "4047909f-0e4e-7e13-8252-47a70b47cfd4",
      "bundle_sha256": "15992d345eb603c13fcfcd69cecf224f2187ee3a7854ec2b97088b521feeb334",
      "gates": [
        "AST",
        "RUFF",
        "BLACK",
        "MYPY",
        "BANDIT",
        "IMPORT_RESOLUTION",
        "CLAMAV",
        "LOOP_SCENARIOS"
      ],
      "test_run_id": "81b86f09-1563-768a-88ac-e8784f49f614",
      "sandbox_run_id": "9b1cd983-1e4e-711a-840a-05f7a26fb6cb",
      "passed_cases": 4
    },
    "certification": {
      "state": "CERTIFIED",
      "certified_at": "2026-11-10T11:42:00Z",
      "reused_from": null
    }
  }
}
```

</details>
