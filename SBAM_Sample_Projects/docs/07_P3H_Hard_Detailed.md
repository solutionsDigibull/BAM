# P3H · Hard · Motor Claims Intake, Fraud Screening and Adjudication Platform

> Detailed record of every input and every output for project **P3H**. Generated from the files in `P3H_Motor_Claims_Adjudication_Platform/`.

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
| Project id | prj-p3h-claims |
| Tenant | tnt-aurelia |
| Workflow | wf-p3h-001 v1.0.0 (FROZEN) |
| Objective | Automate motor claims from first notice of loss to settlement payment: intake validation, coverage, fraud screening, damage and payout adjudication, adjuster routing and claimant communication, under FCA Consumer Duty and GDPR constraints. |
| Macro Skills | 4 |
| Sub-Skills | 9 |
| SOW approved | 2026-11-18T10:15:00Z by fde.insurance@sbam.example (sha256 6e63ad132cadd4d1…) |
| Certified / frozen | 2026-11-19T16:02:00Z / 2026-11-19T16:09:00Z |

```mermaid
flowchart LR
  MS01_Claim_Intake[["Claim Intake"]]
  MS02_Fraud_Screening[["Fraud Screening"]]
  MS03_Claim_Adjudication[["Claim Adjudication"]]
  MS04_Settlement_and_Communication[["Settlement and Communication"]]
  MS01_1_FNOL_Intake_Validator("MS01.1_FNOL_Intake_Validator<br>FNOL Intake Validator")
  MS01_2_Policy_Coverage_Verifier("MS01.2_Policy_Coverage_Verifier<br>Policy Coverage Verifier")
  MS02_1_Fraud_Rule_Scorer("MS02.1_Fraud_Rule_Scorer<br>Fraud Rule Scorer")
  MS02_2_Duplicate_Claim_Detector("MS02.2_Duplicate_Claim_Detector<br>Duplicate Claim Detector")
  MS03_1_Damage_Estimate_Validator("MS03.1_Damage_Estimate_Validator<br>Damage Estimate Validator")
  MS03_2_Payout_Calculator("MS03.2_Payout_Calculator<br>Payout Calculator")
  MS03_3_Adjuster_Assignment_Router("MS03.3_Adjuster_Assignment_Router<br>Adjuster Assignment Router")
  MS04_1_Settlement_Payment_Instructor("MS04.1_Settlement_Payment_Instructor<br>Settlement Payment Instructor")
  MS04_2_Claimant_Notification_Dispatcher("MS04.2_Claimant_Notification_Dispatcher<br>Claimant Notification Dispatcher")
  MS01_Claim_Intake -.-> MS01_1_FNOL_Intake_Validator
  MS01_Claim_Intake -.-> MS01_2_Policy_Coverage_Verifier
  MS02_Fraud_Screening -.-> MS02_1_Fraud_Rule_Scorer
  MS02_Fraud_Screening -.-> MS02_2_Duplicate_Claim_Detector
  MS03_Claim_Adjudication -.-> MS03_1_Damage_Estimate_Validator
  MS03_Claim_Adjudication -.-> MS03_2_Payout_Calculator
  MS03_Claim_Adjudication -.-> MS03_3_Adjuster_Assignment_Router
  MS04_Settlement_and_Communication -.-> MS04_1_Settlement_Payment_Instructor
  MS04_Settlement_and_Communication -.-> MS04_2_Claimant_Notification_Dispatcher
  MS01_1_FNOL_Intake_Validator --> MS01_2_Policy_Coverage_Verifier
  MS01_2_Policy_Coverage_Verifier --> MS02_1_Fraud_Rule_Scorer
  MS02_1_Fraud_Rule_Scorer --> MS02_2_Duplicate_Claim_Detector
  MS02_2_Duplicate_Claim_Detector --> MS03_1_Damage_Estimate_Validator
  MS03_1_Damage_Estimate_Validator --> MS03_2_Payout_Calculator
  MS03_2_Payout_Calculator --> MS03_3_Adjuster_Assignment_Router
  MS03_3_Adjuster_Assignment_Router --> MS04_1_Settlement_Payment_Instructor
  MS04_1_Settlement_Payment_Instructor --> MS04_2_Claimant_Notification_Dispatcher
```

_Dotted: Macro Skill contains Sub-Skill. Solid: N · next step._

## 2. Inputs: client documents

Uploaded by the FDE to `input/` (10 files).

| # | File | What it is | Type | Loader | Size | Chunks | SHA-256 |
|---|---|---|---|---|---|---|---|
| 1 | 01_RFP_Claims_Transformation.docx | Client RFP with capability requirements | docx | word | 37,753 B | 3 | 0af29725b99e32a3… |
| 2 | 02_Master_Services_SOW_Draft.pdf | MSA schedule 2 draft SOW | pdf | pdf (isolated subprocess) | 2,848 B | 2 | c6cc6041a5212cac… |
| 3 | 03_Claims_Handling_Procedure.md | Operational claims procedure CHP-07 | md | text | 1,208 B | 2 | c519042472d3fc1f… |
| 4 | 04_Fraud_Rules_Catalogue.xlsx | Weighted fraud rules and bands | xlsx | xlsx | 6,053 B | 1 | 1720129b7f057e01… |
| 5 | 05_Policy_and_Claims_Schema.sql | Client base schema (becomes the workflow base schema) | sql | code | 1,063 B | 2 | 8639a8f3e941fc54… |
| 6 | 06_Claims_Core_API_OpenAPI.yaml | Claims Core API (OpenAPI 3) | yaml | structured | 1,694 B | 1 | e036c0a3810de306… |
| 7 | 07_Sample_FNOL_Claims.json | Anonymised sample claims | json | structured | 2,216 B | 1 | 43dcdaa24d1528a7… |
| 8 | 08_Payout_and_Authority_Matrix.csv | Authority limits and excess defaults | csv | tabular | 259 B | 1 | a358150c1dbdbb2f… |
| 9 | 09_Regulatory_Constraints_FCA_GDPR.txt | FCA / GDPR / payment constraints | txt | text | 1,073 B | 2 | fdb594d26fc48624… |
| 10 | 10_Stakeholder_Email_Thread.eml | Stakeholder decisions thread | eml | email | 1,374 B | 2 | 043e4c9baddcbba3… |

### 2.1 `01_RFP_Claims_Transformation.docx`

Client RFP with capability requirements. Parsed into 3 chunk(s), 1,651 characters.

Excerpt (parsed text):

```text
Aurelia Mutual Insurance - RFP: Motor Claims Transformation

1. Introduction
Aurelia Mutual Insurance invites proposals to automate motor claims from first notice of loss (FNOL) to settlement.
Annual volume: 61,000 motor claims; 140 handlers; 3 regional hubs (North, Midlands, South).

2. Objectives
- Reduce average cycle time from 19 to 10 days.
- Reduce fraud leakage (3.4% of paid claims) by screening before payment.
- Evidence consistent, fair-value outcomes under FCA Consumer Duty.
```

### 2.2 `02_Master_Services_SOW_Draft.pdf`

MSA schedule 2 draft SOW. Parsed into 2 chunk(s), 1,074 characters.

Excerpt (parsed text):

```text
Master Services Agreement - Schedule 2: Statement of Work (draft)

1. Overview
Supplier delivers the SBAM-built claims workflow for Aurelia Mutual Insurance, certified and frozen for runtime handover.

2. Users and authority
Claims handlers (authority up to GBP 5,000), senior adjusters (GBP 25,000), SIU investigators, claims finance.

3. Modules
['Module', 'Purpose'] | ['Claim Intake', 'FNOL validation and coverage'] | ['Fraud Screening', 'Rule scoring and duplicate detection'] | ['Claim Adjudication', 'Estimate validation, payout, adjuster routing'] | ['Settlement and Communication', 'Payment instruction and claimant updates']

4. Acceptance
Each skill passes at least 3 loop scenarios inclu…
```

### 2.3 `03_Claims_Handling_Procedure.md`

Operational claims procedure CHP-07. Parsed into 2 chunk(s), 1,208 characters.

Excerpt (parsed text):

```text
# Claims Handling Procedure CHP-07 (Motor)

## 1. FNOL

Mandatory fields: policy number, loss date, loss type, vehicle registration, claimant contact, incident description, third party involved (Y/N).

Claims notified more than 30 days after the loss go to a handler for late-notification review.

## 2. Coverage

Comprehensive covers COLLISION, THEFT, FIRE, WINDSCREEN, VANDALISM. TPFT covers THEFT and FIRE only.

A policy with unpaid premium is referred to underwriting, not declined automatically.

## 3. Fraud

Score with the fraud rules catalogue. Policies younger than 30 days add 25 points. Score >= 60 is referred to SIU and payment is suspended.

## 4. Estimates

If the repair estimate is …
```

### 2.4 `04_Fraud_Rules_Catalogue.xlsx`

Weighted fraud rules and bands. Parsed into 1 chunk(s), 703 characters.

Excerpt (parsed text):

```text
[Fraud Rules]
rule_id | description | weight | active | source
FR-001 | Loss within 30 days of inception | 25 | True | Internal
FR-002 | Claimant has 2+ claims in 12 months | 20 | True | Bureau
FR-003 | Loss reported > 14 days after loss date | 10 | True | Internal
FR-004 | Vehicle registration on bureau watch list | 40 | True | Bureau
FR-005 | Repairer flagged by SIU | 30 | True | SIU
FR-006 | Night-time single-vehicle collision, no witnesses | 15 | True | Internal
FR-007 | Policy address changed within 60 days | 10 | False | Internal
[Bands]
band | min_score | max_score | action
LOW | 0 | 29 | Proceed
MEDIUM | 30 | 59 | Proceed with handler note
HIGH | 60 | 100 | Refer to SIU, suspend paym…
```

### 2.5 `05_Policy_and_Claims_Schema.sql`

Client base schema (becomes the workflow base schema). Parsed into 2 chunk(s), 1,063 characters.

Excerpt (parsed text):

```text
-- Aurelia Claims Core: reference schema extract (read replica). Supplied by Aurelia IT.
-- SBAM uses this as the base schema for the workflow (TD 12.6, rule 1).
CREATE TABLE policies (
    policy_number TEXT PRIMARY KEY,
    status TEXT NOT NULL,              -- IN_FORCE | LAPSED | CANCELLED
    premium_status TEXT NOT NULL,      -- PAID | ARREARS
    covered_perils TEXT NOT NULL,      -- comma separated
    compulsory_excess NUMERIC(10, 2) NOT NULL,
    voluntary_excess NUMERIC(10, 2) NOT NULL DEFAULT 0,
    vehicle_limit NUMERIC(12, 2) NOT NULL,
    inception_date DATE NOT NULL
);
```

### 2.6 `06_Claims_Core_API_OpenAPI.yaml`

Claims Core API (OpenAPI 3). Parsed into 1 chunk(s), 1,694 characters.

Excerpt (parsed text):

```text
openapi: 3.0.3
info:
  title: Aurelia Claims Core API
  version: 5.1.0
servers:
  - url: https://claims-core-uat.aurelia-mutual.example/v5
security:
  - bearerAuth: []
paths:
  /claims:
    post:
      summary: Register FNOL
      requestBody:
        required: true
        content:
          application/json:
            schema: {$ref: "#/components/schemas/Fnol"}
      responses:
        "201": {description: Claim created}
        "422": {description: Validation error}
  /claims/{claimId}:
    get:
      summary: Get claim
      parameters:
        - {name: claimId, in: path, required: true, schema: {type: string, pattern: "^CLM-[0-9]{6}$"}}
      responses:
        "200": {description: Cl…
```

### 2.7 `07_Sample_FNOL_Claims.json`

Anonymised sample claims. Parsed into 1 chunk(s), 2,216 characters.

Excerpt (parsed text):

```text
{
  "source": "Claims Core UAT export, anonymised",
  "claims": [
    {
      "claim_id": "CLM-240117",
      "policy_number": "AUR-MTR-118802",
      "loss_date": "2026-10-28",
      "reported_date": "2026-10-30",
      "loss_type": "COLLISION",
      "vehicle_registration": "AB21 XYZ",
      "region": "North",
      "estimate": 3200.0,
      "labour_rate": 52.0,
      "fraud_rules_hit": [
        "FR-006"
      ]
    },
    {
      "claim_id": "CLM-240119",
      "policy_number": "AUR-MTR-099120",
      "loss_date": "2026-09-14",
      "reported_date": "2026-10-31",
      "loss_type": "VANDALISM",
      "vehicle_registration": "LM70 QRS",
      "region": "South",
      "estimate": 850.0,
 …
```

### 2.8 `08_Payout_and_Authority_Matrix.csv`

Authority limits and excess defaults. Parsed into 1 chunk(s), 259 characters.

Excerpt (parsed text):

```text
role,authority_limit_gbp,can_settle_total_loss,can_override_fraud_hold
CLAIMS_HANDLER,5000,N,N
SENIOR_ADJUSTER,25000,Y,N
CLAIMS_MANAGER,100000,Y,N
SIU_LEAD,0,N,Y

excess_type,default_gbp,,
COMPULSORY,250,,
COMPULSORY_UNDER_25,500,,
VOLUNTARY,0-500 (policy),,
```

### 2.9 `09_Regulatory_Constraints_FCA_GDPR.txt`

FCA / GDPR / payment constraints. Parsed into 2 chunk(s), 1,073 characters.

Excerpt (parsed text):

```text
REGULATORY AND DATA CONSTRAINTS - Aurelia motor claims automation (compliance team, v2)

FCA Consumer Duty (PRIN 2A)
- Outcomes must be consistent: the same facts produce the same payout decision. Keep the inputs and rule version for every decision.
- Customers must receive timely, understandable updates at each key stage (accepted, settled, declined).
- Do not cause foreseeable harm: escalations must reach a human; no silent failures.

FCA ICOBS 8.1
- Claims handled promptly and fairly; do not unreasonably reject a claim.
- Late notification alone is not grounds to decline: route to a handler.
```

### 2.10 `10_Stakeholder_Email_Thread.eml`

Stakeholder decisions thread. Parsed into 2 chunk(s), 1,374 characters.

Excerpt (parsed text):

```text
From: Claims Finance <claims.finance@aurelia-mutual.example>
To: FDE <fde.insurance@sbam.example>
Subject: RE: Claims workflow - scope decisions
Date: Fri, 13 Nov 2026 08:45:00 +0000
Message-ID: <e3fba85a782044f7@mail.example>
Content-Type: text/plain; charset="utf-8"
Content-Transfer-Encoding: quoted-printable
MIME-Version: 1.0

From finance: payment instructions only to verified payees and exactly once p=
er claim - the Claims Core payments API rejects repeats with 409, so treat an=
 existing instruction as done.

-----Original Message-----
From: SIU Lead <siu.lead@aurelia-mutual.example>
To: Head of Claims <claims.head@aurelia-mutual.example>; FDE <fde.insurance@s=
bam.example>
Sent: 2026…
```

## 3. Inputs: admin masters

`input/admin_masters/Admin_Masters_Aurelia_Masters_0.3.xlsx`: imported by the Admin through `POST /api/v1/admin/masters/import (Admin portal, before the FDE starts)`.

| Check | Result |
|---|---|
| structure | PASS (sbam_contracts.masters_workbook.validate_structure, run locally) |
| rows | PASS (sbam_contracts.masters_workbook.parse_workbook, run locally) |
| filetype_frozen_43 | PASS |
| clamav | simulated |
| Rows per master | {"ORGANIZATION": 5, "RULES": 16, "AGENTS": 8, "SKILLS": 9, "TOOLING": 8, "FILETYPE": 43} |
| Workbook sha256 | 3cfd84ff2a531d64470c42c81aa8d02831f9754c73bbcba7d2162daffb8bb368 |

### 3.1 Organization (5)

| org id | company type | brand properties | location | certifications | segment offerings | customers audience | employees roles | data sources | systems tools | assets | fde notes | documents | artifacts |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ORG-HQ-01 | Aurelia Mutual Insurance - HQ (claims operations) | Website: www.aurelia-mutual.example; GBP: Google Maps card; LinkedIn: company page | Aurelia House, 1 Mutual Square, Leedsford, LS1 9AM, United Kingdom | FCA authorised insurer<br>Validity: ongoing (annual attestation 31-03-2027)<br>ISO 27001:2022<br>Validity: 20-09-2027 | Segment / niche: UK personal-lines motor insurance; Offerings: comprehensive and TPFT motor cover | Customers: 410k UK motor policyholders<br>Suppliers: approved repairers, engineers, hire-car providers<br>Audience: brokers and direct customers<br>Other: FCA, Financial Ombudsman Service | Head of Claims (process owner); claims handlers (authority GBP 5k); senior adjusters (GBP 25k); claims managers (GBP 100k); SIU lead; claims finance | 01_RFP_Claims_Transformation.docx<br>02_Master_Services_SOW_Draft.pdf<br>03_Claims_Handling_Procedure.md<br>04_Fraud_Rules_Catalogue.xlsx<br>05_Policy_and_Claims_Schema.sql<br>06_Claims_Core_API_OpenAPI.yaml<br>07_Sample_FNOL_Claims.json<br>08_Payout_and_Authority_Matrix.csv<br>09_Regulatory_Constraints_FCA_GDPR.txt<br>10_Stakeholder_Email_Thread.eml | TF-12 Postgres MCP Pro; TF-C01 FastMCP; TF-46 Stripe (official); TF-19 PaddleOCR; TF-29 pdf | AST-SRV-CC-01 Claims Core UAT | FCA thematic review 2025 action plan; Consumer Duty evidence required | 01_RFP_Claims_Transformation.docx; 02_Master_Services_SOW_Draft.pdf; 03_Claims_Handling_Procedure.md | SBAM workflow wf-p3h-001 |
| ORG-BU-01 | Aurelia Mutual Insurance - North Claims Hub | Website: www.aurelia-mutual.example; GBP: Google Maps card; LinkedIn: company page | Wharf Street 22, Leedsford, LS2 4QA, United Kingdom | ISO 27001:2022<br>Validity: 20-09-2027 | Segment / niche: motor claims North region; Offerings: FNOL, adjudication | Customers: North policyholders<br>Suppliers: North repairer panel<br>Audience: -<br>Other: - | Hub manager; 48 handlers; 9 senior adjusters | 01_RFP_Claims_Transformation.docx | TF-12 Postgres MCP Pro | - | - |  |  |
| ORG-BU-02 | Aurelia Mutual Insurance - Midlands Claims Hub | Website: www.aurelia-mutual.example; GBP: Google Maps card; LinkedIn: company page | 3 Canal Court, Brumwich, B3 2CC, United Kingdom | ISO 27001:2022<br>Validity: 20-09-2027 | Segment / niche: motor claims Midlands; Offerings: FNOL, injury claims | Customers: Midlands policyholders<br>Suppliers: Midlands repairer panel<br>Audience: -<br>Other: - | Hub manager; 51 handlers; 11 senior adjusters (injury skill) | 01_RFP_Claims_Transformation.docx | TF-12 Postgres MCP Pro | - | Injury-skilled adjusters concentrated here |  |  |
| ORG-BU-03 | Aurelia Mutual Insurance - South Claims Hub | Website: www.aurelia-mutual.example; GBP: Google Maps card; LinkedIn: company page | 18 Harbour View, Portsea, PO1 3HH, United Kingdom | ISO 27001:2022<br>Validity: 20-09-2027 | Segment / niche: motor claims South; Offerings: FNOL, total loss | Customers: South policyholders<br>Suppliers: South repairer panel; salvage agents<br>Audience: -<br>Other: - | Hub manager; 41 handlers; 8 senior adjusters (total-loss skill) | 01_RFP_Claims_Transformation.docx | TF-12 Postgres MCP Pro | - | - |  |  |
| ORG-BU-04 | Aurelia Mutual Insurance - Special Investigations Unit | Website: www.aurelia-mutual.example; GBP: Google Maps card; LinkedIn: company page | Aurelia House, 1 Mutual Square, Leedsford, LS1 9AM, United Kingdom | - | Segment / niche: fraud investigation; Offerings: SIU referrals, bureau checks | Customers: internal (claims hubs)<br>Suppliers: fraud bureau data provider<br>Audience: -<br>Other: police liaison | SIU lead (fraud-hold owner); 6 investigators | 01_RFP_Claims_Transformation.docx | TF-12 Postgres MCP Pro | - | Referral status never disclosed to claimants (GDPR Sch 2) |  |  |

### 3.2 Rules (16)

| rule id | rule type description | source evidence | mapping enforcement | stop review condition | owner version | record status | effective expiry | skill ref | prompts |
|---|---|---|---|---|---|---|---|---|---|
| RULE-CLM-001 | Rule / Type: FNOL completeness / Validation; Description: Mandatory FNOL fields present; loss reported within 30 days or routed to a handler. | Source: CHP-07 s1; RFP C-01; approval: Head of Claims; evidence: SBAM test scenarios for SK-CLM-FNOL-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-FNOL-01; Inputs: claim_id, loss_type, policy_number, reporting_delay_days; Enforce: every loop pass; Gate: SK-CLM-FNOL-01: fields_complete == True AND reported_in_time == True | Missing fields after 3 passes or late report: handler contacts claimant (never auto-decline). | Owner: Head of Claims; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-FNOL-01 | {"system": "", "micro": []} |
| RULE-CLM-002 | Rule / Type: Coverage / Policy; Description: Policy in force, premium paid, peril covered (Comprehensive: 5 perils; TPFT: theft and fire). | Source: CHP-07 s2; RFP C-02; approval: Underwriting manager; evidence: SBAM test scenarios for SK-CLM-COVER-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-COVER-01; Inputs: claim_id, loss_type, policy_number; Enforce: every loop pass; Gate: SK-CLM-COVER-01: policy_in_force == True AND peril_covered == True | Unpaid premium or uncovered peril: underwriting referral. | Owner: Underwriting manager; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-COVER-01 | {"system": "", "micro": []} |
| RULE-CLM-004 | Rule / Type: Estimate validation / Calculation; Description: Estimate >= 60% of market value goes to total-loss review; labour within 5% of the agreed rate card. | Source: CHP-07 s4; RFP C-05; approval: Engineering lead; evidence: SBAM test scenarios for SK-CLM-EST-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-EST-01; Inputs: claim_id, estimate_amount, labour_rate; Enforce: every loop pass; Gate: SK-CLM-EST-01: within_total_loss_ratio == True AND labour_rate_ok == True | Total loss or rate dispute after 3 passes: engineer inspection. | Owner: Engineering lead; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-EST-01 | {"system": "", "micro": []} |
| RULE-CLM-005 | Rule / Type: Payout / Calculation; Description: Payout = approved amount - compulsory - voluntary excess, floor 0, cap vehicle limit. | Source: CHP-07 s5; authority matrix; approval: Head of Claims; evidence: SBAM test scenarios for SK-CLM-PAY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-PAY-01; Inputs: approved_amount, claim_id; Enforce: every loop pass; Gate: SK-CLM-PAY-01: payout_valid == True AND within_authority == True | Above handler authority: senior adjuster sign-off. | Owner: Head of Claims; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-PAY-01 | {"system": "", "micro": []} |
| RULE-CLM-006 | Rule / Type: Adjuster routing / Decision/routing; Description: Least-loaded adjuster in region with the needed skill; max 35 open cases. | Source: Head of Claims email 12-11-2026; approval: Claims team managers; evidence: SBAM test scenarios for SK-CLM-ROUTE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-ROUTE-01; Inputs: claim_id, complexity; Enforce: every loop pass; Gate: SK-CLM-ROUTE-01: has_capacity == True AND skill_match == True | No fit after 3 passes: team manager assigns. | Owner: Claims team managers; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-ROUTE-01 | {"system": "", "micro": []} |
| RULE-CLM-007 | Rule / Type: Payment instruction / Policy; Description: One instruction per settlement, to a verified payee, for the approved amount. | Source: FIN-POL-03; claims finance email 13-11-2026; approval: Claims finance manager; evidence: SBAM test scenarios for SK-CLM-SETTLE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-SETTLE-01; Inputs: claim_id, payee_type, payout_amount; Enforce: every loop pass; Gate: SK-CLM-SETTLE-01: payee_ok == True AND amount_matches == True | Unverified payee or amount mismatch: hold for claims finance. | Owner: Claims finance manager; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-SETTLE-01 | {"system": "", "micro": []} |
| RULE-SIU-001 | Rule / Type: Fraud scoring / Estimation; Description: Weighted fraud rules; policies under 30 days add 25 points. | Source: Fraud rules catalogue; CHP-07 s3; approval: SIU lead; evidence: SBAM test scenarios for SK-SIU-SCORE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-SIU-SCORE-01; Inputs: claim_id, claimed_amount, policy_age_days; Enforce: every loop pass; Gate: SK-SIU-SCORE-01: rules_evaluated == True AND below_threshold == True | Bureau data incomplete after 2 passes: SIU referral. | Owner: SIU lead; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-SIU-SCORE-01 | {"system": "", "micro": []} |
| RULE-SIU-002 | Rule / Type: SIU referral threshold / Policy; Description: Score >= 60 is referred to SIU and payment is suspended. | Source: CHP-07 s3; SIU lead email 12-11-2026; approval: SIU lead; evidence: SBAM test scenarios for SK-SIU-SCORE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-SIU-SCORE-01; Inputs: claim_id, claimed_amount, policy_age_days; Enforce: every loop pass; Gate: SK-SIU-SCORE-01: rules_evaluated == True AND below_threshold == True | HIGH band: suspend payment, create referral. | Owner: SIU lead; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-SIU-SCORE-01 | {"system": "", "micro": []} |
| RULE-SIU-003 | Rule / Type: Linked claims / Policy; Description: Claims on the same vehicle within 14 days are held for SIU, never auto-paid. | Source: SIU lead email 12-11-2026; approval: SIU lead; evidence: SBAM test scenarios for SK-SIU-DUP-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-SIU-DUP-01; Inputs: claim_id, vehicle_registration; Enforce: every loop pass; Gate: SK-SIU-DUP-01: search_completed == True AND duplicate_found == False | Linked claim found: hold for SIU. | Owner: SIU lead; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-SIU-DUP-01 | {"system": "", "micro": []} |
| RULE-FCA-001 | Rule / Type: Consumer Duty consistency / Policy; Description: Same facts give the same payout; keep inputs and rule version per decision. | Source: Regulatory constraints v2 (PRIN 2A); approval: Compliance officer; evidence: SBAM test scenarios for SK-CLM-PAY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-PAY-01; Inputs: approved_amount, claim_id; Enforce: every loop pass; Gate: SK-CLM-PAY-01: payout_valid == True AND within_authority == True | Missing decision evidence: block settlement and review. | Owner: Compliance officer; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-PAY-01 | {"system": "", "micro": []} |
| RULE-FCA-002 | Rule / Type: Customer communication / Policy; Description: Timely, plain-language updates at accepted, settled and declined stages. | Source: Regulatory constraints v2 (PRIN 2A, ICOBS 8.1); approval: Compliance officer; evidence: SBAM test scenarios for SK-CLM-NOTIFY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-NOTIFY-01; Inputs: claim_id, claim_status; Enforce: every loop pass; Gate: SK-CLM-NOTIFY-01: consent_ok == True AND template_ok == True | No compliant channel: handler call task. | Owner: Compliance officer; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-NOTIFY-01 | {"system": "", "micro": []} |
| RULE-GDPR-001 | Rule / Type: Consent and SIU non-disclosure / Policy; Description: Contact only on consented channels (post is the fallback); never disclose an SIU referral. | Source: Regulatory constraints v2 (UK GDPR, Sch 2); approval: Data protection officer; evidence: SBAM test scenarios for SK-CLM-NOTIFY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-NOTIFY-01; Inputs: claim_id, claim_status; Enforce: every loop pass; Gate: SK-CLM-NOTIFY-01: consent_ok == True AND template_ok == True | No consent or referral status: do not send. | Owner: Data protection officer; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-NOTIFY-01 | {"system": "", "micro": []} |
| RULE-GDPR-002 | Rule / Type: Data residency and retention / Policy; Description: Claimant data stays in the UK region; decision records kept 7 years then deleted. | Source: RFP s4; regulatory constraints v2; approval: Data protection officer; evidence: SBAM test scenarios for SK-CLM-FNOL-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-FNOL-01; Inputs: claim_id, loss_type, policy_number, reporting_delay_days; Enforce: every loop pass; Gate: SK-CLM-FNOL-01: fields_complete == True AND reported_in_time == True | Non-UK storage or missing retention tag: stop and review. | Owner: Data protection officer; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-FNOL-01 | {"system": "", "micro": []} |
| RULE-FIN-001 | Rule / Type: Payment idempotency / Validation; Description: Payment API calls carry an Idempotency-Key; a 409 means the instruction already exists. | Source: Claims Core API v5 spec; approval: Claims finance manager; evidence: SBAM test scenarios for SK-CLM-SETTLE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-SETTLE-01; Inputs: claim_id, payee_type, payout_amount; Enforce: every loop pass; Gate: SK-CLM-SETTLE-01: payee_ok == True AND amount_matches == True | Unknown payment state: read state, do not resend. | Owner: Claims finance manager; Version: v1 | Active; approved 2026-11-18 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-SETTLE-01 | {"system": "", "micro": []} |
| RULE-EDGE-REOPEN | Rule / Type: Settled claim reopened / Policy test case; Description: Proposed edge case: a SETTLED claim reopened with a supplementary estimate. | Source: Claims workshop 13-11-2026; approval: Head of Claims; evidence: SBAM test scenarios for SK-CLM-PAY-01, SK-SIU-SCORE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-PAY-01; SK-SIU-SCORE-01; Inputs: n/a; Enforce: every loop pass; Gate: design review | New payout only for the difference; SIU re-screen if > GBP 2,000. | Owner: Head of Claims; Version: v1 | Proposed edge-case design; not executed | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-PAY-01; SK-SIU-SCORE-01 | {"system": "", "micro": []} |
| RULE-EDGE-CONSENT | Rule / Type: Consent withdrawn mid-claim / Policy test case; Description: Proposed edge case: claimant withdraws SMS consent after FNOL. | Source: Regulatory constraints v2; approval: Data protection officer; evidence: SBAM test scenarios for SK-CLM-NOTIFY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; ORG-BU-04; Skills: SK-CLM-NOTIFY-01; Inputs: n/a; Enforce: every loop pass; Gate: design review | Fall back to post; record the change. | Owner: Data protection officer; Version: v1 | Proposed edge-case design; not executed | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-CLM-NOTIFY-01 | {"system": "", "micro": []} |

### 3.3 Agents (8)

| agent id | agent name | kind | type | reference | source | tools | model |
|---|---|---|---|---|---|---|---|
| AG-CLM-01 | Claim Intake Agent - Validates first notice of loss (FNOL) data and confirms the policy covers the loss. | Agent | Internal |  | Built in BuLLM | TF-12 Postgres MCP Pro; TF-C01 FastMCP | Claude Sonnet 5.5 |
| AG-SIU-01 | Fraud Screening Agent - Scores each claim against the fraud rules catalogue and checks for duplicate or linked claims. | Agent | Internal |  | Built in BuLLM | TF-12 Postgres MCP Pro; TF-C01 FastMCP | Claude Sonnet 5.5 |
| AG-CLM-02 | Claim Adjudication Agent - Validates repairer estimates, calculates the payout and routes complex claims to the right adjuster. | Agent | Internal |  | Built in BuLLM | TF-12 Postgres MCP Pro; TF-C01 FastMCP | Claude Sonnet 5.5 |
| AG-CLM-03 | Settlement and Communication Agent - Issues payment instructions for settled claims and keeps the claimant informed. | Agent | Internal |  | Built in BuLLM | TF-12 Postgres MCP Pro; TF-C01 FastMCP | Claude Sonnet 5.5 |
| AG-CLM-04 | Subrogation Recovery Agent - identifies third-party recovery opportunities | Agent | Proposed | Enhances: AG-CLM-02 - Claim Adjudication Agent | Built in BuLLM | TF-12 Postgres MCP Pro; LLM | Claude Sonnet 5.5 |
| AG-SIU-02 | Fraud Bureau Connector - fetches bureau hits for a claim | Agent | Third-party |  | Imported - MCP server | Fraud bureau API | Claude Sonnet 5.5 |
| AS-01 | Claims Handler Assistant - drafts claimant letters and summarises claim files | Assistant | Internal | Cross-cutting: all claim stages | Built in BuLLM | LLM; TF-29 pdf | Claude Sonnet 5.5 |
| AS-02 | Compliance Evidence Assistant - assembles Consumer Duty decision evidence | Assistant | Internal | Cross-cutting: adjudication, settlement | Built in BuLLM | LLM; TF-30 xlsx | Claude Sonnet 5.5 |

### 3.4 Skills (9)

| skill id | skill | instruction | source data | automation | tech stack | variables | outcome | next | references |
|---|---|---|---|---|---|---|---|---|---|
| SK-CLM-FNOL-01 | FNOL Intake Validator | A claimant or broker submits a first notice of loss; Check mandatory FNOL fields, loss date and reporting delay; Verify all mandatory fields are present and the loss was reported within the policy reporting window | claim_id; policy_number; loss_type; reporting_delay_days; tables claims, claim_fields, fnol_required_fields | Trigger · a claimant or broker submits a first notice of loss | FastMCP action tool validate_fnol_intake; fixed check verify_fnol_completeness; PostgreSQL | intake_status, fields_complete, reported_in_time, missing_count; max_iterations 3 | Verify all mandatory fields are present and the loss was reported within the policy reporting window (audit: fnol_intake_handoff) | SK-CLM-COVER-01 Policy Coverage Verifier | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-CLM-COVER-01 | Policy Coverage Verifier | An FNOL is accepted; Look up the policy and check it was in force on the loss date and covers the loss type; Verify policy in force, premium paid and the loss type is a covered peril | claim_id; policy_number; loss_type; tables policies, claims | Trigger · an FNOL is accepted | FastMCP action tool verify_policy_coverage; fixed check verify_coverage_terms; PostgreSQL | coverage_status, policy_in_force, peril_covered, cover_level; max_iterations 2 | Verify policy in force, premium paid and the loss type is a covered peril (audit: coverage_check_handoff) | SK-SIU-SCORE-01 Fraud Rule Scorer | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-SIU-SCORE-01 | Fraud Rule Scorer | A claim is confirmed as covered; Apply the weighted fraud rules and compute a fraud score; Verify every active rule was evaluated and the score is below the SIU referral threshold | claim_id; policy_age_days; claimed_amount; tables fraud_rules, fraud_rule_hits, fraud_rule_runs | Trigger · a claim is confirmed as covered | FastMCP action tool score_fraud_rules; fixed check verify_fraud_score; PostgreSQL | fraud_band, fraud_score, rules_evaluated, below_threshold; max_iterations 2 | Verify every active rule was evaluated and the score is below the SIU referral threshold (audit: fraud_score_handoff) | SK-SIU-DUP-01 Duplicate Claim Detector | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-SIU-DUP-01 | Duplicate Claim Detector | A claim has been fraud scored; Search for claims on the same vehicle registration within 14 days of the loss date; Verify the search ran and no open claim matches the vehicle and loss window | claim_id; vehicle_registration; tables claims | Trigger · a claim has been fraud scored | FastMCP action tool detect_duplicate_claim; fixed check verify_duplicate_claim_search; PostgreSQL | duplicate_status, duplicate_found, search_completed, linked_count; max_iterations 2 | Verify the search ran and no open claim matches the vehicle and loss window (audit: duplicate_claim_handoff) | SK-CLM-EST-01 Damage Estimate Validator | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-CLM-EST-01 | Damage Estimate Validator | An approved repairer uploads a damage estimate; Compare the estimate with the vehicle's market value and the labour-rate card; Verify the estimate is below the total-loss ratio and labour rates are within the agreed card | claim_id; estimate_amount; labour_rate; tables vehicles, repairer_rates, claims | Trigger · an approved repairer uploads a damage estimate | FastMCP action tool validate_damage_estimate; fixed check verify_estimate_limits; PostgreSQL | estimate_status, within_total_loss_ratio, labour_rate_ok, damage_ratio; max_iterations 3 | Verify the estimate is below the total-loss ratio and labour rates are within the agreed card (audit: estimate_check_handoff) | SK-CLM-PAY-01 Payout Calculator | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-CLM-PAY-01 | Payout Calculator | A damage estimate is approved; Calculate the settlement payout: approved amount minus excess, capped at the policy limit; Verify the payout is non-negative, within the policy limit and within the handler's authority | claim_id; approved_amount; tables policies, handlers, claims | Trigger · a damage estimate is approved | FastMCP action tool calculate_payout; fixed check verify_payout_limits; PostgreSQL | payout_status, payout_amount, payout_valid, within_authority; max_iterations 2 | Verify the payout is non-negative, within the policy limit and within the handler's authority (audit: payout_calc_handoff) | SK-CLM-ROUTE-01 Adjuster Assignment Router | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-CLM-ROUTE-01 | Adjuster Assignment Router | A claim needs human adjudication (referral, total loss or injury); Pick the least-loaded adjuster with the required skill and authority; Verify the adjuster has capacity and the skill for the claim's complexity | claim_id; complexity; tables adjusters, claims | Trigger · a claim needs human adjudication (referral, total loss or injury) | FastMCP action tool assign_adjuster; fixed check verify_adjuster_fit; PostgreSQL | assignment_status, adjuster_id, has_capacity, skill_match; max_iterations 3 | Verify the adjuster has capacity and the skill for the claim's complexity (audit: adjuster_assignment_handoff) | SK-CLM-SETTLE-01 Settlement Payment Instructor | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-CLM-SETTLE-01 | Settlement Payment Instructor | A payout is calculated and approved; Create a payment instruction to the claimant's or repairer's verified account; Verify the payee account is verified, the amount matches the approved payout and no instruction already exists | claim_id; payout_amount; payee_type; tables claims, payees, payment_instructions | Trigger · a payout is calculated and approved | FastMCP action tool issue_payment_instruction; fixed check verify_payment_instruction; PostgreSQL | instruction_status, payee_ok, amount_matches, instruction_ref; max_iterations 2 | Verify the payee account is verified, the amount matches the approved payout and no instruction already exists (audit: payment_instruction_handoff) | SK-CLM-NOTIFY-01 Claimant Notification Dispatcher | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-CLM-NOTIFY-01 | Claimant Notification Dispatcher | A claim changes to a customer-facing status; Send the status update by the claimant's consented channel with plain-language content; Verify consent exists for the channel and the template is approved for the status | claim_id; claim_status; tables claimants, message_templates, claims | Trigger · a claim changes to a customer-facing status | FastMCP action tool dispatch_claimant_update; fixed check verify_notification_compliance; PostgreSQL | dispatch_status, channel, consent_ok, template_ok; max_iterations 3 | Verify consent exists for the channel and the template is approved for the status (audit: claimant_notification_handoff) | Workflow complete | Aurelia HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |

### 3.5 Tooling (8)

| tooling id | tool name | category | links path | owner access | record status | source version checked at | refresh frequency | record type | source tab | bullm badge |
|---|---|---|---|---|---|---|---|---|---|---|
| TF-11 | MCP reference servers | MCPs | modelcontextprotocol/servers | Aurelia IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | MCP server | Repo Library | - |
| TF-12 | Postgres MCP Pro | MCPs | github.com/crystaldba/postgres-mcp | Aurelia IT / project connection | Active | Snapshot 01-11-2026 | Monthly re-pull | MCP server | Repo Library | - |
| TF-C01 | FastMCP | Frameworks | github.com/jlowin/fastmcp | Aurelia IT / project connection | Active | Snapshot 01-11-2026 | Monthly re-pull | Framework | Tech Stack | BuLLM Tested |
| TF-19 | PaddleOCR | OSS | PaddlePaddle/PaddleOCR | Aurelia IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | OSS repo | Repo Library | BuLLM Recommended |
| TF-29 | pdf | Skills | github.com/anthropics/skills (pdf) | Aurelia IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Skill | Skill Library | - |
| TF-30 | xlsx | Skills | github.com/anthropics/skills (xlsx) | Aurelia IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Skill | Skill Library | - |
| TF-40 | FastAPI | Frameworks | github.com/fastapi/fastapi | Aurelia IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Framework | Tech Stack | - |
| TF-46 | Stripe (official) | Enterprise systems | github.com/stripe/agent-toolkit | Aurelia IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Enterprise system | Repo Library | BuLLM Recommended |

The workbook's Filetype tab carries the platform's frozen 43 rows unchanged.

## 4. Ingestion and knowledge

Pipeline: DocumentIngestion (per file): scan_clamav -> detect_type -> parse_document -> ocr_document -> score_relevance. Result: {'parsed': 10, 'rejected': 0, 'pipeline_state': 'INGESTING -> KNOWLEDGE_BUILDING'}.

OKF bundle (`output/02_knowledge/okf-bundle/`):

| Part | Content | SHA-256 |
|---|---|---|
| entities.jsonl | 51 entities {'Organization': 1, 'Module': 4, 'Feature': 9, 'DataTable': 15, 'BusinessRule': 14, 'Threshold': 8} | 64b1339087d59ebb… |
| relations.jsonl | 50 relations {'REQUIRES': 4, 'HAS_FEATURE': 9, 'USES_TABLE': 23, 'GOVERNED_BY': 14} | adf244320140426d… |
| chunks.jsonl | 17 chunks (full normalized text of every document) | 00639d5e7119d0ae… |
| masters.jsonl | 46 master entries | 408daa27032b683c… |
| coverage.json | per-document chunk/entity coverage | b911d619b18aa3a5… |

Graph engine: cognee 1.6.5 (dataset sbam_<tenant>_<project>). Knowledge version id `5c16663d-427f-7849-8781-400ab59ef3de`.

## 5. SOW (approved)

Version history: GENERATED (sbam-sow) → IN_REVIEW -> APPROVED (fde.insurance@sbam.example). Then `sow_approved -> ProjectPipeline: create_workflow -> extract_macro_skills -> extract_sub_skills`.

<details><summary>Full approved SOW (click to expand)</summary>

Client: **Aurelia Mutual Insurance** · Version 2 (approved) · SHA-256 `6e63ad132cadd4d15b4cdeb9d8c2304b9bb93d4ed8144b7d0991b30438e3ee75`

### 1. Overview

Aurelia Mutual Insurance (Insurance (motor, personal lines)). Objective: Automate motor claims from first notice of loss to settlement payment: intake validation, coverage, fraud screening, damage and payout adjudication, adjuster routing and claimant communication, under FCA Consumer Duty and GDPR constraints. Background: Aurelia handles 61,000 motor claims a year with 140 handlers. Average cycle time is 19 days against a 10-day target; 3.4% of paid claims are later found fraudulent; complaint volumes about slow settlement rose 22% last year. History: A 2025 FCA thematic review asked Aurelia to evidence fair-value outcomes and consistent settlement decisions.


_Citations: chk-01-000_

### 2. Users and authority

Motor claims team member working the claim queue. Authority: May settle claims up to their delegated authority; fraud referrals go to SIU.


_Citations: chk-01-001, chk-02-000_

### 3. Scope

In scope: Claim Intake; Fraud Screening; Claim Adjudication; Settlement and Communication. Out of scope: items listed as exclusions or out of scope in the client documents.


_Citations: chk-10-000, chk-10-001_

### 4. Modules

- **SOW-4.1 Claim Intake** (AG-CLM-01): Validates first notice of loss (FNOL) data and confirms the policy covers the loss.
- **SOW-4.2 Fraud Screening** (AG-SIU-01): Scores each claim against the fraud rules catalogue and checks for duplicate or linked claims.
- **SOW-4.3 Claim Adjudication** (AG-CLM-02): Validates repairer estimates, calculates the payout and routes complex claims to the right adjuster.
- **SOW-4.4 Settlement and Communication** (AG-CLM-03): Issues payment instructions for settled claims and keeps the claimant informed.

_Citations: chk-01-000, chk-01-001, chk-01-002, chk-02-000_

### 5. Features


#### SOW-5.1.1 FNOL Intake Validator
- Trigger: A claimant or broker submits a first notice of loss
- Action: Check mandatory FNOL fields, loss date and reporting delay
- Check: Verify all mandatory fields are present and the loss was reported within the policy reporting window
- Bound: Allow up to 3 passes to collect missing fields, then escalate to a claims handler
- Inputs: claim_id, policy_number, loss_type, reporting_delay_days
- State re-read each pass: missing_fields, claim_status
- Tools: action `validate_fnol_intake`, check `verify_fnol_completeness`
- Tables: claims, claim_fields, fnol_required_fields; audit `fnol_intake_handoff`
- Success: Verify all mandatory fields are present and the loss was reported within the policy reporting window within 3 passes
- Messages: Status: Validating FNOL -> Looping [Pass 1/3] / Status: FNOL accepted / Status: Escalated - handler to contact claimant
- Alerts: Notify the intake team lead on escalation

#### SOW-5.1.2 Policy Coverage Verifier
- Trigger: An FNOL is accepted
- Action: Look up the policy and check it was in force on the loss date and covers the loss type
- Check: Verify policy in force, premium paid and the loss type is a covered peril
- Bound: Allow up to 2 passes (policy admin sync delay), then refer to underwriting
- Inputs: claim_id, policy_number, loss_type
- State re-read each pass: policy_status, covered_perils, premium_paid
- Tools: action `verify_policy_coverage`, check `verify_coverage_terms`
- Tables: policies, claims; audit `coverage_check_handoff`
- Success: Verify policy in force, premium paid and the loss type is a covered peril within 2 passes
- Messages: Status: Checking cover -> Looping [Pass 1/2] / Status: Loss is covered / Status: Escalated - underwriting referral
- Alerts: Notify underwriting on a coverage referral

#### SOW-5.2.1 Fraud Rule Scorer
- Trigger: A claim is confirmed as covered
- Action: Apply the weighted fraud rules and compute a fraud score
- Check: Verify every active rule was evaluated and the score is below the SIU referral threshold
- Bound: Allow up to 2 scoring passes (bureau data refresh), then refer to SIU
- Inputs: claim_id, policy_age_days, claimed_amount
- State re-read each pass: triggered_weight, rules_pending
- Tools: action `score_fraud_rules`, check `verify_fraud_score`
- Tables: fraud_rules, fraud_rule_hits, fraud_rule_runs; audit `fraud_score_handoff`
- Success: Verify every active rule was evaluated and the score is below the SIU referral threshold within 2 passes
- Messages: Status: Fraud scoring -> Looping [Pass 1/2] / Status: Fraud score below threshold / Status: Escalated - referred to SIU
- Alerts: Create an SIU referral for HIGH band claims

#### SOW-5.2.2 Duplicate Claim Detector
- Trigger: A claim has been fraud scored
- Action: Search for claims on the same vehicle registration within 14 days of the loss date
- Check: Verify the search ran and no open claim matches the vehicle and loss window
- Bound: Allow up to 2 search passes, then hold the claim for SIU
- Inputs: claim_id, vehicle_registration
- State re-read each pass: linked_claims
- Tools: action `detect_duplicate_claim`, check `verify_duplicate_claim_search`
- Tables: claims; audit `duplicate_claim_handoff`
- Success: Verify the search ran and no open claim matches the vehicle and loss window within 2 passes
- Messages: Status: Searching linked claims -> Looping [Pass 1/2] / Status: No duplicate claim / Status: Escalated - linked claim held for SIU
- Alerts: Alert SIU on a linked claim

#### SOW-5.3.1 Damage Estimate Validator
- Trigger: An approved repairer uploads a damage estimate
- Action: Compare the estimate with the vehicle's market value and the labour-rate card
- Check: Verify the estimate is below the total-loss ratio and labour rates are within the agreed card
- Bound: Allow up to 3 passes for repairer revisions, then send to an engineer
- Inputs: claim_id, estimate_amount, labour_rate
- State re-read each pass: market_value, agreed_labour_rate
- Tools: action `validate_damage_estimate`, check `verify_estimate_limits`
- Tables: vehicles, repairer_rates, claims; audit `estimate_check_handoff`
- Success: Verify the estimate is below the total-loss ratio and labour rates are within the agreed card within 3 passes
- Messages: Status: Checking estimate -> Looping [Pass 1/3] / Status: Estimate approved for repair / Status: Escalated - engineer inspection
- Alerts: Notify the engineer pool on total-loss review

#### SOW-5.3.2 Payout Calculator
- Trigger: A damage estimate is approved
- Action: Calculate the settlement payout: approved amount minus excess, capped at the policy limit
- Check: Verify the payout is non-negative, within the policy limit and within the handler's authority
- Bound: Allow up to 2 calculation passes, then refer to a senior adjuster
- Inputs: claim_id, approved_amount
- State re-read each pass: total_excess, policy_limit, handler_authority
- Tools: action `calculate_payout`, check `verify_payout_limits`
- Tables: policies, handlers, claims; audit `payout_calc_handoff`
- Success: Verify the payout is non-negative, within the policy limit and within the handler's authority within 2 passes
- Messages: Status: Calculating payout -> Looping [Pass 1/2] / Status: Payout calculated / Status: Escalated - senior adjuster authority needed
- Alerts: Notify the senior adjuster queue when authority is exceeded

#### SOW-5.3.3 Adjuster Assignment Router
- Trigger: A claim needs human adjudication (referral, total loss or injury)
- Action: Pick the least-loaded adjuster with the required skill and authority
- Check: Verify the adjuster has capacity and the skill for the claim's complexity
- Bound: Allow up to 3 assignment passes, then escalate to the claims team manager
- Inputs: claim_id, complexity
- State re-read each pass: candidate_id, candidate_load, candidate_skills
- Tools: action `assign_adjuster`, check `verify_adjuster_fit`
- Tables: adjusters, claims; audit `adjuster_assignment_handoff`
- Success: Verify the adjuster has capacity and the skill for the claim's complexity within 3 passes
- Messages: Status: Assigning adjuster -> Looping [Pass 1/3] / Status: Adjuster assigned / Status: Escalated - team manager to assign
- Alerts: Notify the claims team manager when no adjuster fits

#### SOW-5.4.1 Settlement Payment Instructor
- Trigger: A payout is calculated and approved
- Action: Create a payment instruction to the claimant's or repairer's verified account
- Check: Verify the payee account is verified, the amount matches the approved payout and no instruction already exists
- Bound: Allow up to 2 instruction passes, then escalate to claims finance
- Inputs: claim_id, payout_amount, payee_type
- State re-read each pass: approved_payout, payee_verified, existing_instructions
- Tools: action `issue_payment_instruction`, check `verify_payment_instruction`
- Tables: claims, payees, payment_instructions; audit `payment_instruction_handoff`
- Success: Verify the payee account is verified, the amount matches the approved payout and no instruction already exists within 2 passes
- Messages: Status: Issuing payment -> Looping [Pass 1/2] / Status: Payment instruction issued / Status: Escalated - claims finance review
- Alerts: Alert claims finance when a payment is held

#### SOW-5.4.2 Claimant Notification Dispatcher
- Trigger: A claim changes to a customer-facing status
- Action: Send the status update by the claimant's consented channel with plain-language content
- Check: Verify consent exists for the channel and the template is approved for the status
- Bound: Allow up to 3 dispatch passes, then fall back to a handler call task
- Inputs: claim_id, claim_status
- State re-read each pass: preferred_channel, channel_consent, approved_templates
- Tools: action `dispatch_claimant_update`, check `verify_notification_compliance`
- Tables: claimants, message_templates, claims; audit `claimant_notification_handoff`
- Success: Verify consent exists for the channel and the template is approved for the status within 3 passes
- Messages: Status: Notifying claimant -> Looping [Pass 1/3] / Status: Claimant notified / Status: Escalated - handler call task created
- Alerts: Create a handler call task when no compliant channel exists

_Citations: chk-01-001, chk-01-002_

### 6. Data and integrations

Tables: adjusters, claim_fields, claimants, claims, fnol_required_fields, fraud_rule_hits, fraud_rule_runs, fraud_rules, handlers, message_templates, payees, payment_instructions, policies, repairer_rates, vehicles
Secrets (names only): CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY, PAYMENT_GATEWAY_KEY, NOTIFY_SMS_API_KEY

_Citations: chk-01-002, chk-05-000_

### 7. Rules and constraints

Rules: RULE-CLM-001, RULE-CLM-002, RULE-CLM-004, RULE-CLM-005, RULE-CLM-006, RULE-CLM-007, RULE-FCA-001, RULE-FCA-002, RULE-FIN-001, RULE-GDPR-001, RULE-GDPR-002, RULE-SIU-001, RULE-SIU-002, RULE-SIU-003

_Citations: chk-01-001, chk-01-002_

### 8. Deliverables and acceptance

One certified, frozen Workflow (version 1.0.0): every Sub-Skill passes AST and static gates and at least 3 loop scenarios; export package with manifests, code, schema.sql and evidence.


_Citations: chk-02-000_

### 9. Assumptions and open points

Secrets are supplied by the client as project connections (never in code). Runtime deployment to SRIM is out of SBAM scope.


_Citations: chk-01-000_

</details>

## 6. ISATVON breakdown

### MS01_Claim_Intake · Claim Intake

Validates first notice of loss (FNOL) data and confirms the policy covers the loss. Agent master: `AG-CLM-01`. SOW refs: SOW-4.1.

#### MS01.1_FNOL_Intake_Validator: FNOL Intake Validator

Skill master `SK-CLM-FNOL-01` · rules RULE-CLM-001, RULE-GDPR-002 · SOW SOW-5.1.1 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a claimant or broker submits a first notice of loss. Action: Check mandatory FNOL fields, loss date and reporting delay. Check: Verify all mandatory fields are present and the loss was reported within the policy reporting window. Bound: Allow up to 3 passes to collect missing fields, then escalate to a claims handler. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: A claimant or broker submits a first notice of loss<br>Action Step: Count missing mandatory fields and compute the reporting delay in days.<br>Fixed Check: Programmatically evaluate fields_complete == True AND reported_in_time == True.<br>Loop or Resolve: up to 3 passes, then success or escalation |
| S · required inputs | claim_id, policy_number, loss_type, reporting_delay_days |
| S · fresh state (every pass) | prior_passes, missing_fields, claim_status |
| A · action step | Count missing mandatory fields and compute the reporting delay in days. |
| A · acceptance check | Programmatically evaluate fields_complete == True AND reported_in_time == True. |
| T · action tool / fixed check tool | `validate_fnol_intake` / `verify_fnol_completeness` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 3 |
| V · success_gate | `fields_complete == True AND reported_in_time == True` |
| V · no_op_condition | `claim_status == 'CLOSED'` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 3000ms timeout per intake cycle |
| V · tables | claims, claim_fields, fnol_required_fields, fnol_intake_handoff |
| V · parameters | max_reporting_delay_days=30 |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"intake_status": ["ACCEPTED", "INCOMPLETE"], "fields_complete": "boolean", "reported_in_time": "boolean", "missing_count": "integer"} |
| O · state handoff | `fnol_intake_handoff` (append_only): iteration_pass, claim_id, missing_count, decision |
| O · success criteria | Verify all mandatory fields are present and the loss was reported within the policy reporting window within 3 passes |
| N · UI updates | Status: Validating FNOL -> Looping [Pass 1/3]<br>Status: FNOL accepted<br>Status: Escalated - handler to contact claimant |
| N · DB updates / alerts | Set claims.status to INTAKE_ACCEPTED or INCOMPLETE / Notify the intake team lead on escalation |
| N · next | MS01.2_Policy_Coverage_Verifier |

#### MS01.2_Policy_Coverage_Verifier: Policy Coverage Verifier

Skill master `SK-CLM-COVER-01` · rules RULE-CLM-002 · SOW SOW-5.1.2 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by an FNOL is accepted. Action: Look up the policy and check it was in force on the loss date and covers the loss type. Check: Verify policy in force, premium paid and the loss type is a covered peril. Bound: Allow up to 2 passes (policy admin sync delay), then refer to underwriting. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: An FNOL is accepted<br>Action Step: Read policy status, premium status and covered perils for the claim's policy.<br>Fixed Check: Programmatically evaluate policy_in_force == True AND peril_covered == True.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | claim_id, policy_number, loss_type |
| S · fresh state (every pass) | prior_passes, policy_status, covered_perils, premium_paid |
| A · action step | Read policy status, premium status and covered perils for the claim's policy. |
| A · acceptance check | Programmatically evaluate policy_in_force == True AND peril_covered == True. |
| T · action tool / fixed check tool | `verify_policy_coverage` / `verify_coverage_terms` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `policy_in_force == True AND peril_covered == True` |
| V · no_op_condition | `policy_status is None` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 4000ms timeout per coverage cycle |
| V · tables | policies, claims, coverage_check_handoff |
| V · parameters | - |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"coverage_status": ["COVERED", "NOT_COVERED"], "policy_in_force": "boolean", "peril_covered": "boolean", "cover_level": "string"} |
| O · state handoff | `coverage_check_handoff` (append_only): iteration_pass, claim_id, policy_number, decision |
| O · success criteria | Verify policy in force, premium paid and the loss type is a covered peril within 2 passes |
| N · UI updates | Status: Checking cover -> Looping [Pass 1/2]<br>Status: Loss is covered<br>Status: Escalated - underwriting referral |
| N · DB updates / alerts | Set claims.coverage_status / Notify underwriting on a coverage referral |
| N · next | MS02.1_Fraud_Rule_Scorer |

### MS02_Fraud_Screening · Fraud Screening

Scores each claim against the fraud rules catalogue and checks for duplicate or linked claims. Agent master: `AG-SIU-01`. SOW refs: SOW-4.2.

#### MS02.1_Fraud_Rule_Scorer: Fraud Rule Scorer

Skill master `SK-SIU-SCORE-01` · rules RULE-SIU-001, RULE-SIU-002 · SOW SOW-5.2.1 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a claim is confirmed as covered. Action: Apply the weighted fraud rules and compute a fraud score. Check: Verify every active rule was evaluated and the score is below the SIU referral threshold. Bound: Allow up to 2 scoring passes (bureau data refresh), then refer to SIU. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: A claim is confirmed as covered<br>Action Step: Sum the weights of triggered fraud rules for the claim and compare with the referral threshold.<br>Fixed Check: Programmatically evaluate rules_evaluated == True AND below_threshold == True.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | claim_id, policy_age_days, claimed_amount |
| S · fresh state (every pass) | prior_passes, triggered_weight, rules_pending |
| A · action step | Sum the weights of triggered fraud rules for the claim and compare with the referral threshold. |
| A · acceptance check | Programmatically evaluate rules_evaluated == True AND below_threshold == True. |
| T · action tool / fixed check tool | `score_fraud_rules` / `verify_fraud_score` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `rules_evaluated == True AND below_threshold == True` |
| V · no_op_condition | `claimed_amount <= 0` |
| V · escalation_condition | `below_threshold == False OR prior_passes >= max_iterations` |
| V · budget_limit | 6000ms timeout per scoring cycle |
| V · tables | fraud_rules, fraud_rule_hits, fraud_rule_runs, fraud_score_handoff |
| V · parameters | referral_threshold=60, new_policy_days=30, new_policy_weight=25 |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"fraud_band": ["LOW", "MEDIUM", "HIGH"], "fraud_score": "integer", "rules_evaluated": "boolean", "below_threshold": "boolean"} |
| O · state handoff | `fraud_score_handoff` (append_only): iteration_pass, claim_id, fraud_score, decision |
| O · success criteria | Verify every active rule was evaluated and the score is below the SIU referral threshold within 2 passes |
| N · UI updates | Status: Fraud scoring -> Looping [Pass 1/2]<br>Status: Fraud score below threshold<br>Status: Escalated - referred to SIU |
| N · DB updates / alerts | Set claims.fraud_score and claims.fraud_band / Create an SIU referral for HIGH band claims |
| N · next | MS02.2_Duplicate_Claim_Detector |

#### MS02.2_Duplicate_Claim_Detector: Duplicate Claim Detector

Skill master `SK-SIU-DUP-01` · rules RULE-SIU-003 · SOW SOW-5.2.2 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a claim has been fraud scored. Action: Search for claims on the same vehicle registration within 14 days of the loss date. Check: Verify the search ran and no open claim matches the vehicle and loss window. Bound: Allow up to 2 search passes, then hold the claim for SIU. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: A claim has been fraud scored<br>Action Step: Count other claims on the same vehicle registration with a loss date within the duplicate window.<br>Fixed Check: Programmatically evaluate search_completed == True AND duplicate_found == False.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | claim_id, vehicle_registration |
| S · fresh state (every pass) | prior_passes, linked_claims |
| A · action step | Count other claims on the same vehicle registration with a loss date within the duplicate window. |
| A · acceptance check | Programmatically evaluate search_completed == True AND duplicate_found == False. |
| T · action tool / fixed check tool | `detect_duplicate_claim` / `verify_duplicate_claim_search` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `search_completed == True AND duplicate_found == False` |
| V · no_op_condition | `vehicle_registration == ''` |
| V · escalation_condition | `duplicate_found == True OR prior_passes >= max_iterations` |
| V · budget_limit | 3000ms timeout per search cycle |
| V · tables | claims, duplicate_claim_handoff |
| V · parameters | duplicate_window_days=14 |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"duplicate_status": ["CLEAR", "LINKED"], "duplicate_found": "boolean", "search_completed": "boolean", "linked_count": "integer"} |
| O · state handoff | `duplicate_claim_handoff` (append_only): iteration_pass, claim_id, linked_count, decision |
| O · success criteria | Verify the search ran and no open claim matches the vehicle and loss window within 2 passes |
| N · UI updates | Status: Searching linked claims -> Looping [Pass 1/2]<br>Status: No duplicate claim<br>Status: Escalated - linked claim held for SIU |
| N · DB updates / alerts | Link matched claims in claim_links / Alert SIU on a linked claim |
| N · next | MS03.1_Damage_Estimate_Validator |

### MS03_Claim_Adjudication · Claim Adjudication

Validates repairer estimates, calculates the payout and routes complex claims to the right adjuster. Agent master: `AG-CLM-02`. SOW refs: SOW-4.3.

#### MS03.1_Damage_Estimate_Validator: Damage Estimate Validator

Skill master `SK-CLM-EST-01` · rules RULE-CLM-004 · SOW SOW-5.3.1 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by an approved repairer uploads a damage estimate. Action: Compare the estimate with the vehicle's market value and the labour-rate card. Check: Verify the estimate is below the total-loss ratio and labour rates are within the agreed card. Bound: Allow up to 3 passes for repairer revisions, then send to an engineer. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: An approved repairer uploads a damage estimate<br>Action Step: Compute the estimate-to-market-value ratio and the labour-rate variance.<br>Fixed Check: Programmatically evaluate within_total_loss_ratio == True AND labour_rate_ok == True.<br>Loop or Resolve: up to 3 passes, then success or escalation |
| S · required inputs | claim_id, estimate_amount, labour_rate |
| S · fresh state (every pass) | prior_passes, market_value, agreed_labour_rate |
| A · action step | Compute the estimate-to-market-value ratio and the labour-rate variance. |
| A · acceptance check | Programmatically evaluate within_total_loss_ratio == True AND labour_rate_ok == True. |
| T · action tool / fixed check tool | `validate_damage_estimate` / `verify_estimate_limits` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 3 |
| V · success_gate | `within_total_loss_ratio == True AND labour_rate_ok == True` |
| V · no_op_condition | `market_value is None` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 4000ms timeout per estimate cycle |
| V · tables | vehicles, repairer_rates, claims, estimate_check_handoff |
| V · parameters | total_loss_ratio=0.6, labour_tolerance=0.05 |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"estimate_status": ["REPAIR", "TOTAL_LOSS_REVIEW", "RATE_DISPUTE"], "within_total_loss_ratio": "boolean", "labour_rate_ok": "boolean", "damage_ratio": "number"} |
| O · state handoff | `estimate_check_handoff` (append_only): iteration_pass, claim_id, damage_ratio, decision |
| O · success criteria | Verify the estimate is below the total-loss ratio and labour rates are within the agreed card within 3 passes |
| N · UI updates | Status: Checking estimate -> Looping [Pass 1/3]<br>Status: Estimate approved for repair<br>Status: Escalated - engineer inspection |
| N · DB updates / alerts | Set claims.estimate_status / Notify the engineer pool on total-loss review |
| N · next | MS03.2_Payout_Calculator |

#### MS03.2_Payout_Calculator: Payout Calculator

Skill master `SK-CLM-PAY-01` · rules RULE-CLM-005, RULE-FCA-001 · SOW SOW-5.3.2 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a damage estimate is approved. Action: Calculate the settlement payout: approved amount minus excess, capped at the policy limit. Check: Verify the payout is non-negative, within the policy limit and within the handler's authority. Bound: Allow up to 2 calculation passes, then refer to a senior adjuster. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: A damage estimate is approved<br>Action Step: Apply the compulsory and voluntary excess and the policy limit to the approved amount.<br>Fixed Check: Programmatically evaluate payout_valid == True AND within_authority == True.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | claim_id, approved_amount |
| S · fresh state (every pass) | prior_passes, total_excess, policy_limit, handler_authority |
| A · action step | Apply the compulsory and voluntary excess and the policy limit to the approved amount. |
| A · acceptance check | Programmatically evaluate payout_valid == True AND within_authority == True. |
| T · action tool / fixed check tool | `calculate_payout` / `verify_payout_limits` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `payout_valid == True AND within_authority == True` |
| V · no_op_condition | `approved_amount <= 0` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 2000ms timeout per calculation cycle |
| V · tables | policies, handlers, claims, payout_calc_handoff |
| V · parameters | - |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"payout_status": ["CALCULATED", "REFER"], "payout_amount": "number", "payout_valid": "boolean", "within_authority": "boolean"} |
| O · state handoff | `payout_calc_handoff` (append_only): iteration_pass, claim_id, payout_amount, decision |
| O · success criteria | Verify the payout is non-negative, within the policy limit and within the handler's authority within 2 passes |
| N · UI updates | Status: Calculating payout -> Looping [Pass 1/2]<br>Status: Payout calculated<br>Status: Escalated - senior adjuster authority needed |
| N · DB updates / alerts | Set claims.payout_amount / Notify the senior adjuster queue when authority is exceeded |
| N · next | MS03.3_Adjuster_Assignment_Router |

#### MS03.3_Adjuster_Assignment_Router: Adjuster Assignment Router

Skill master `SK-CLM-ROUTE-01` · rules RULE-CLM-006 · SOW SOW-5.3.3 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a claim needs human adjudication (referral, total loss or injury). Action: Pick the least-loaded adjuster with the required skill and authority. Check: Verify the adjuster has capacity and the skill for the claim's complexity. Bound: Allow up to 3 assignment passes, then escalate to the claims team manager. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: A claim needs human adjudication (referral, total loss or injury)<br>Action Step: Read the best adjuster candidate and their open-case load and assign the claim.<br>Fixed Check: Programmatically evaluate has_capacity == True AND skill_match == True.<br>Loop or Resolve: up to 3 passes, then success or escalation |
| S · required inputs | claim_id, complexity |
| S · fresh state (every pass) | prior_passes, candidate_id, candidate_load, candidate_skills |
| A · action step | Read the best adjuster candidate and their open-case load and assign the claim. |
| A · acceptance check | Programmatically evaluate has_capacity == True AND skill_match == True. |
| T · action tool / fixed check tool | `assign_adjuster` / `verify_adjuster_fit` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 3 |
| V · success_gate | `has_capacity == True AND skill_match == True` |
| V · no_op_condition | `complexity == 'STANDARD'` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 3000ms timeout per assignment cycle |
| V · tables | adjusters, claims, adjuster_assignment_handoff |
| V · parameters | max_open_cases=35 |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"assignment_status": ["ASSIGNED", "UNASSIGNED"], "adjuster_id": "string", "has_capacity": "boolean", "skill_match": "boolean"} |
| O · state handoff | `adjuster_assignment_handoff` (append_only): iteration_pass, claim_id, adjuster_id, decision |
| O · success criteria | Verify the adjuster has capacity and the skill for the claim's complexity within 3 passes |
| N · UI updates | Status: Assigning adjuster -> Looping [Pass 1/3]<br>Status: Adjuster assigned<br>Status: Escalated - team manager to assign |
| N · DB updates / alerts | Set claims.adjuster_id; Increment adjusters.open_cases / Notify the claims team manager when no adjuster fits |
| N · next | MS04.1_Settlement_Payment_Instructor |

### MS04_Settlement_and_Communication · Settlement and Communication

Issues payment instructions for settled claims and keeps the claimant informed. Agent master: `AG-CLM-03`. SOW refs: SOW-4.4.

#### MS04.1_Settlement_Payment_Instructor: Settlement Payment Instructor

Skill master `SK-CLM-SETTLE-01` · rules RULE-CLM-007, RULE-FIN-001 · SOW SOW-5.4.1 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a payout is calculated and approved. Action: Create a payment instruction to the claimant's or repairer's verified account. Check: Verify the payee account is verified, the amount matches the approved payout and no instruction already exists. Bound: Allow up to 2 instruction passes, then escalate to claims finance. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: A payout is calculated and approved<br>Action Step: Build the payment instruction for the approved payout and the verified payee.<br>Fixed Check: Programmatically evaluate payee_verified == True AND amount_matches == True.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | claim_id, payout_amount, payee_type |
| S · fresh state (every pass) | prior_passes, approved_payout, payee_verified, existing_instructions |
| A · action step | Build the payment instruction for the approved payout and the verified payee. |
| A · acceptance check | Programmatically evaluate payee_verified == True AND amount_matches == True. |
| T · action tool / fixed check tool | `issue_payment_instruction` / `verify_payment_instruction` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `payee_ok == True AND amount_matches == True` |
| V · no_op_condition | `existing_instructions > 0` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 5000ms timeout per instruction cycle |
| V · tables | claims, payees, payment_instructions, payment_instruction_handoff |
| V · parameters | - |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"instruction_status": ["ISSUED", "HELD"], "payee_ok": "boolean", "amount_matches": "boolean", "instruction_ref": "string"} |
| O · state handoff | `payment_instruction_handoff` (append_only): iteration_pass, claim_id, instruction_ref, decision |
| O · success criteria | Verify the payee account is verified, the amount matches the approved payout and no instruction already exists within 2 passes |
| N · UI updates | Status: Issuing payment -> Looping [Pass 1/2]<br>Status: Payment instruction issued<br>Status: Escalated - claims finance review |
| N · DB updates / alerts | Insert payment_instructions row; Set claims.status to SETTLED / Alert claims finance when a payment is held |
| N · next | MS04.2_Claimant_Notification_Dispatcher |

#### MS04.2_Claimant_Notification_Dispatcher: Claimant Notification Dispatcher

Skill master `SK-CLM-NOTIFY-01` · rules RULE-GDPR-001, RULE-FCA-002 · SOW SOW-5.4.2 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a claim changes to a customer-facing status. Action: Send the status update by the claimant's consented channel with plain-language content. Check: Verify consent exists for the channel and the template is approved for the status. Bound: Allow up to 3 dispatch passes, then fall back to a handler call task. |
| I · user role | Claims handler / senior adjuster: Motor claims team member working the claim queue (May settle claims up to their delegated authority; fraud referrals go to SIU) |
| I · task steps | Trigger: A claim changes to a customer-facing status<br>Action Step: Pick the consented channel and render the approved template for the claim status.<br>Fixed Check: Programmatically evaluate consent_ok == True AND template_ok == True.<br>Loop or Resolve: up to 3 passes, then success or escalation |
| S · required inputs | claim_id, claim_status |
| S · fresh state (every pass) | prior_passes, preferred_channel, channel_consent, approved_templates |
| A · action step | Pick the consented channel and render the approved template for the claim status. |
| A · acceptance check | Programmatically evaluate consent_ok == True AND template_ok == True. |
| T · action tool / fixed check tool | `dispatch_claimant_update` / `verify_notification_compliance` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 3 |
| V · success_gate | `consent_ok == True AND template_ok == True` |
| V · no_op_condition | `claim_status == 'REFERRED'` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 2000ms timeout per dispatch cycle |
| V · tables | claimants, message_templates, claims, claimant_notification_handoff |
| V · parameters | - |
| V · secrets (names) | CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY |
| O · output schema | {"dispatch_status": ["SENT", "NOT_SENT"], "channel": ["EMAIL", "SMS", "POST"], "consent_ok": "boolean", "template_ok": "boolean"} |
| O · state handoff | `claimant_notification_handoff` (append_only): iteration_pass, claim_id, channel, decision |
| O · success criteria | Verify consent exists for the channel and the template is approved for the status within 3 passes |
| N · UI updates | Status: Notifying claimant -> Looping [Pass 1/3]<br>Status: Claimant notified<br>Status: Escalated - handler call task created |
| N · DB updates / alerts | Insert claimant_messages row / Create a handler call task when no compliant channel exists |
| N · next | Workflow complete |

## 7. Build and test per Sub-Skill

### MS01.1_FNOL_Intake_Validator

Temporal `build-59d414f7-6e57-771a-865c-509c10fa4dba-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:ac8a3f8de2cd0412efb65de494457573c92a8bf31215faa0d734da9c62593105` · bundle `20f0134a68a08987…` · template fastmcp-loopy 1.0.1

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
| success_gate | `fields_complete == True AND reported_in_time == True` | fields_complete, reported_in_time |
| no_op_condition | `claim_status == 'CLOSED'` | claim_status |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| complete_collision_fnol | {"claim_id": "CLM-240117", "policy_number": "AUR-MTR-118802", "loss_type": "COLLISION", "reporting_delay_days": 2} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| missing_fields_collected_on_pass_2 | {"claim_id": "CLM-240118", "policy_number": "AUR-MTR-120441", "loss_type": "THEFT", "reporting_delay_days": 1} | SUCCESS in 2 | SUCCESS | 2 | 2 | PASS |
| late_report_escalates | {"claim_id": "CLM-240119", "policy_number": "AUR-MTR-099120", "loss_type": "VANDALISM", "reporting_delay_days": 47} | ESCALATED | ESCALATED | 3 | 3 | PASS |
| closed_claim_noop | {"claim_id": "CLM-230002", "policy_number": "AUR-MTR-099120", "loss_type": "FIRE", "reporting_delay_days": 3} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/3]",
    "fresh_state": {
      "prior_passes": 0,
      "missing_fields": 0,
      "claim_status": "NEW"
    },
    "action_output": {
      "intake_status": "ACCEPTED",
      "fields_complete": true,
      "reported_in_time": true,
      "missing_count": 0,
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "fields_complete": true,
      "reported_in_time": true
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
"""Action tool for Sub-Skill MS01.1_FNOL_Intake_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "validate_fnol_intake"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def validate_fnol_intake(
    claim_id: str,
    policy_number: str,
    loss_type: Literal["COLLISION", "THEFT", "FIRE", "WINDSCREEN", "VANDALISM"],
    reporting_delay_days: int,
) -> dict[str, Any]:
    """Count missing mandatory fields and compute the reporting delay in days.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, missing_count,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    missing = int(current.missing_fields or 0)
    max_delay = int(state.PARAMETERS["max_reporting_delay_days"])
    fields_complete = missing == 0
    reported_in_time = reporting_delay_days <= max_delay
    decision = "ACCEPTED" if fields_complete and reported_in_time else "INCOMPLETE"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        missing_count=missing,
        decision=decision,
    )
    return {
        "intake_status": decision,
        "fields_complete": fields_complete,
        "reported_in_time": reported_in_time,
        "missing_count": missing,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS01.1_FNOL_Intake_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_fnol_completeness"
GATE_OUTPUTS: tuple[str, ...] = (
    "fields_complete",
    "reported_in_time",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_fnol_completeness(
    claim_id: str,
    policy_number: str,
    loss_type: Literal["COLLISION", "THEFT", "FIRE", "WINDSCREEN", "VANDALISM"],
    reporting_delay_days: int,
) -> dict[str, Any]:
    """Programmatically evaluate fields_complete == True AND reported_in_time == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    max_delay = int(state.PARAMETERS["max_reporting_delay_days"])
    return {
        "fields_complete": int(current.missing_fields or 0) == 0,
        "reported_in_time": reporting_delay_days <= max_delay,
    }
    # <<< LLM_BODY:check
```

</details>

Certification `ffaca027-5f9b-7404-89de-6feb13489f2b`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=20f0134a68a089875d7b71031b2f37558ac0276ae2535f6e391618553c4521de, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS01.2_Policy_Coverage_Verifier

Temporal `build-f514a3ea-1ffb-7ce3-8981-5233499b8370-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:2ef63913510835bbe829933d398c835a8c5e3b4dce212ac7962a504de925aa16` · bundle `b1aa91690a3cc120…` · template fastmcp-loopy 1.0.1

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
| budget_ms | 4000 |  |
| success_gate | `policy_in_force == True AND peril_covered == True` | peril_covered, policy_in_force |
| no_op_condition | `policy_status is None` | policy_status |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| comprehensive_collision_covered | {"claim_id": "CLM-240117", "policy_number": "AUR-MTR-118802", "loss_type": "COLLISION"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| tpft_collision_not_covered | {"claim_id": "CLM-240120", "policy_number": "AUR-MTR-130007", "loss_type": "COLLISION"} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| lapsed_premium_escalates | {"claim_id": "CLM-240121", "policy_number": "AUR-MTR-101552", "loss_type": "THEFT"} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| unknown_policy_noop | {"claim_id": "CLM-240122", "policy_number": "AUR-MTR-000000", "loss_type": "FIRE"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "policy_status": "IN_FORCE",
      "covered_perils": "COLLISION,THEFT,FIRE,WINDSCREEN,VANDALISM",
      "premium_paid": true
    },
    "action_output": {
      "coverage_status": "COVERED",
      "policy_in_force": true,
      "peril_covered": true,
      "cover_level": "COMPREHENSIVE",
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "policy_in_force": true,
      "peril_covered": true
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
"""Action tool for Sub-Skill MS01.2_Policy_Coverage_Verifier.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "verify_policy_coverage"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_policy_coverage(
    claim_id: str,
    policy_number: str,
    loss_type: Literal["COLLISION", "THEFT", "FIRE", "WINDSCREEN", "VANDALISM"],
) -> dict[str, Any]:
    """Read policy status, premium status and covered perils for the claim's policy.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, policy_number,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    perils = [p.strip() for p in str(current.covered_perils or "").split(",") if p.strip()]
    policy_in_force = current.policy_status == "IN_FORCE" and bool(current.premium_paid)
    peril_covered = loss_type in perils
    cover_level = "COMPREHENSIVE" if len(perils) >= 4 else "THIRD_PARTY_FIRE_THEFT"
    decision = "COVERED" if policy_in_force and peril_covered else "NOT_COVERED"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        policy_number=policy_number,
        decision=decision,
    )
    return {
        "coverage_status": decision,
        "policy_in_force": policy_in_force,
        "peril_covered": peril_covered,
        "cover_level": cover_level,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS01.2_Policy_Coverage_Verifier.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_coverage_terms"
GATE_OUTPUTS: tuple[str, ...] = (
    "policy_in_force",
    "peril_covered",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_coverage_terms(
    claim_id: str,
    policy_number: str,
    loss_type: Literal["COLLISION", "THEFT", "FIRE", "WINDSCREEN", "VANDALISM"],
) -> dict[str, Any]:
    """Programmatically evaluate policy_in_force == True AND peril_covered == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    perils = [p.strip() for p in str(current.covered_perils or "").split(",") if p.strip()]
    return {
        "policy_in_force": current.policy_status == "IN_FORCE" and bool(current.premium_paid),
        "peril_covered": loss_type in perils,
    }
    # <<< LLM_BODY:check
```

</details>

Certification `1fb994f3-2d6a-7b94-88ea-3e6ebff1cdb7`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=b1aa91690a3cc1205c6c8f525f7995c95300ba73ddb9355aee07fc40c34ac521, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS02.1_Fraud_Rule_Scorer

Temporal `build-1fb0aaad-1cf3-764d-8eb0-947c4091ecf7-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:fb097a4e30f1a62b6ff0900f3bc272d4a32456322a80813b0929b717518bded6` · bundle `07149357413a0038…` · template fastmcp-loopy 1.0.1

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
| budget_ms | 6000 |  |
| success_gate | `rules_evaluated == True AND below_threshold == True` | below_threshold, rules_evaluated |
| no_op_condition | `claimed_amount <= 0` | claimed_amount |
| escalation_condition | `below_threshold == False OR prior_passes >= max_iterations` | below_threshold, max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| low_risk_claim | {"claim_id": "CLM-240117", "policy_age_days": 840, "claimed_amount": 3200.0} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| new_policy_plus_hits_referred | {"claim_id": "CLM-240123", "policy_age_days": 12, "claimed_amount": 14500.0} | ESCALATED | ESCALATED | 1 | 1 | PASS |
| bureau_rules_complete_on_pass_2 | {"claim_id": "CLM-240124", "policy_age_days": 400, "claimed_amount": 2100.0} | SUCCESS in 2 | SUCCESS | 2 | 2 | PASS |
| zero_amount_noop | {"claim_id": "CLM-240125", "policy_age_days": 400, "claimed_amount": 0.0} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "triggered_weight": 10,
      "rules_pending": 0
    },
    "action_output": {
      "fraud_band": "LOW",
      "fraud_score": 10,
      "rules_evaluated": true,
      "below_threshold": true,
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "rules_evaluated": true,
      "below_threshold": true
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
"""Action tool for Sub-Skill MS02.1_Fraud_Rule_Scorer.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "score_fraud_rules"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def score_fraud_rules(
    claim_id: str,
    policy_age_days: int,
    claimed_amount: float,
) -> dict[str, Any]:
    """Sum the weights of triggered fraud rules for the claim and compare with the referral
    threshold.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, fraud_score,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    score = int(current.triggered_weight or 0)
    if policy_age_days < int(state.PARAMETERS["new_policy_days"]):
        score += int(state.PARAMETERS["new_policy_weight"])
    threshold = int(state.PARAMETERS["referral_threshold"])
    band = "HIGH" if score >= threshold else "MEDIUM" if score >= threshold // 2 else "LOW"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        fraud_score=score,
        decision=band,
    )
    return {
        "fraud_band": band,
        "fraud_score": score,
        "rules_evaluated": int(current.rules_pending or 0) == 0,
        "below_threshold": score < threshold,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS02.1_Fraud_Rule_Scorer.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_fraud_score"
GATE_OUTPUTS: tuple[str, ...] = (
    "rules_evaluated",
    "below_threshold",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_fraud_score(
    claim_id: str,
    policy_age_days: int,
    claimed_amount: float,
) -> dict[str, Any]:
    """Programmatically evaluate rules_evaluated == True AND below_threshold == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    score = int(current.triggered_weight or 0)
    if policy_age_days < int(state.PARAMETERS["new_policy_days"]):
        score += int(state.PARAMETERS["new_policy_weight"])
    return {
        "rules_evaluated": int(current.rules_pending or 0) == 0,
        "below_threshold": score < int(state.PARAMETERS["referral_threshold"]),
    }
    # <<< LLM_BODY:check
```

</details>

Certification `26191be5-8683-71d5-84d9-2588f3d5a330`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=07149357413a0038ee0f2702196fae405fd0aba521ac932d5b83dc0cd9c34a36, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS02.2_Duplicate_Claim_Detector

Temporal `build-d125235b-456a-7049-8598-e8c696b35b1e-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:3ecf358876d6a47585408ef9ee48b2cdab6cd61df59fd0bf64d96f14758ede75` · bundle `3e55f979688b4301…` · template fastmcp-loopy 1.0.1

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
| budget_ms | 3000 |  |
| success_gate | `search_completed == True AND duplicate_found == False` | duplicate_found, search_completed |
| no_op_condition | `vehicle_registration == ''` | vehicle_registration |
| escalation_condition | `duplicate_found == True OR prior_passes >= max_iterations` | duplicate_found, max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 3/3 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| no_linked_claims | {"claim_id": "CLM-240117", "vehicle_registration": "AB21 XYZ"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| same_vehicle_within_window | {"claim_id": "CLM-240126", "vehicle_registration": "KD19 PLM"} | ESCALATED | ESCALATED | 1 | 1 | PASS |
| missing_registration_noop | {"claim_id": "CLM-240127", "vehicle_registration": ""} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "linked_claims": 0
    },
    "action_output": {
      "duplicate_status": "CLEAR",
      "duplicate_found": false,
      "search_completed": true,
      "linked_count": 0,
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "search_completed": true,
      "duplicate_found": false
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
"""Action tool for Sub-Skill MS02.2_Duplicate_Claim_Detector.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "detect_duplicate_claim"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def detect_duplicate_claim(
    claim_id: str,
    vehicle_registration: str,
) -> dict[str, Any]:
    """Count other claims on the same vehicle registration with a loss date within the
    duplicate window.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, linked_count,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    linked = int(current.linked_claims or 0)
    decision = "LINKED" if linked else "CLEAR"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        linked_count=linked,
        decision=decision,
    )
    return {
        "duplicate_status": decision,
        "duplicate_found": linked > 0,
        "search_completed": True,
        "linked_count": linked,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS02.2_Duplicate_Claim_Detector.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_duplicate_claim_search"
GATE_OUTPUTS: tuple[str, ...] = (
    "duplicate_found",
    "search_completed",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_duplicate_claim_search(
    claim_id: str,
    vehicle_registration: str,
) -> dict[str, Any]:
    """Programmatically evaluate search_completed == True AND duplicate_found == False.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    return {
        "search_completed": current.linked_claims is not None,
        "duplicate_found": int(current.linked_claims or 0) > 0,
    }
    # <<< LLM_BODY:check
```

</details>

Certification `b101f9a3-f181-7724-8157-65b40fa75aa0`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=3e55f979688b43018af61f866c18579352d8c02db8e0a0eb859b0b4c682a44e4, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS03.1_Damage_Estimate_Validator

Temporal `build-b3c54345-1b82-7052-8353-b81ffa446e8a-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:bfd15a6dd2609f0d5a163a8be6a202ad3564357ace0ec4a5e81f389b8bc07726` · bundle `90778c8af7b6e8ab…` · template fastmcp-loopy 1.0.1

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
| budget_ms | 4000 |  |
| success_gate | `within_total_loss_ratio == True AND labour_rate_ok == True` | labour_rate_ok, within_total_loss_ratio |
| no_op_condition | `market_value is None` | market_value |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| repairable_within_rates | {"claim_id": "CLM-240117", "estimate_amount": 3200.0, "labour_rate": 52.0} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| total_loss_escalates | {"claim_id": "CLM-240128", "estimate_amount": 9100.0, "labour_rate": 50.0} | ESCALATED | ESCALATED | 3 | 3 | PASS |
| repairer_revises_rate_on_pass_2 | {"claim_id": "CLM-240129", "estimate_amount": 2400.0, "labour_rate": 54.0} | SUCCESS in 2 | SUCCESS | 2 | 2 | PASS |
| no_valuation_noop | {"claim_id": "CLM-240130", "estimate_amount": 1500.0, "labour_rate": 50.0} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/3]",
    "fresh_state": {
      "prior_passes": 0,
      "market_value": 14800.0,
      "agreed_labour_rate": 52.0
    },
    "action_output": {
      "estimate_status": "REPAIR",
      "within_total_loss_ratio": true,
      "labour_rate_ok": true,
      "damage_ratio": 0.216,
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "within_total_loss_ratio": true,
      "labour_rate_ok": true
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
"""Action tool for Sub-Skill MS03.1_Damage_Estimate_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "validate_damage_estimate"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def validate_damage_estimate(
    claim_id: str,
    estimate_amount: float,
    labour_rate: float,
) -> dict[str, Any]:
    """Compute the estimate-to-market-value ratio and the labour-rate variance.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, damage_ratio,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    value = float(current.market_value or 0)
    ratio = round(estimate_amount / value, 3) if value else 1.0
    agreed = float(current.agreed_labour_rate or 0)
    within = ratio < float(state.PARAMETERS["total_loss_ratio"])
    labour_ok = agreed > 0 and labour_rate <= agreed * (
        1 + float(state.PARAMETERS["labour_tolerance"])
    )
    decision = (
        "REPAIR" if within and labour_ok else "TOTAL_LOSS_REVIEW" if not within else "RATE_DISPUTE"
    )
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        damage_ratio=ratio,
        decision=decision,
    )
    return {
        "estimate_status": decision,
        "within_total_loss_ratio": within,
        "labour_rate_ok": labour_ok,
        "damage_ratio": ratio,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS03.1_Damage_Estimate_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_estimate_limits"
GATE_OUTPUTS: tuple[str, ...] = (
    "within_total_loss_ratio",
    "labour_rate_ok",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_estimate_limits(
    claim_id: str,
    estimate_amount: float,
    labour_rate: float,
) -> dict[str, Any]:
    """Programmatically evaluate within_total_loss_ratio == True AND labour_rate_ok == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    value = float(current.market_value or 0)
    agreed = float(current.agreed_labour_rate or 0)
    tolerance = float(state.PARAMETERS["labour_tolerance"])
    return {
        "within_total_loss_ratio": bool(value)
        and estimate_amount / value < float(state.PARAMETERS["total_loss_ratio"]),
        "labour_rate_ok": agreed > 0 and labour_rate <= agreed * (1 + tolerance),
    }
    # <<< LLM_BODY:check
```

</details>

Certification `3951a277-d623-7764-800d-998f51272c0c`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=90778c8af7b6e8abed48d338fef57a155d1fc6346b62f66dc25de426ac1e6f2d, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS03.2_Payout_Calculator

Temporal `build-8e2240ee-a2b8-7c4d-8061-2094f0dc4c90-1` · code attempts 2 (corrections used 1/2) · final **CERTIFIED**

Manifest hash `sha256:8d28d72b962048d7b32177bdff189da8e3b4f95ae2292c2778cf30effaa8aa66` · bundle `ad1de5548615abdc…` · template fastmcp-loopy 1.0.1

**Stages:** build_manifest → check_libraries → render_skeleton → generate_bodies (sbam-codegen) → assemble (black) → ast_gate → static_gate → generate_tests (sbam-testgen) → build_promptfoo_suite → run_sandbox_tests (loop harness) → certify_sub_skill

**Gates**

| Attempt | Gate | Status | Executed | Tool | Findings |
|---|---|---|---|---|---|
| 1 | AST | FAIL | local |  | AST_NO_MANUAL_LOOP action_tool.py:33 while loop in a tool body: iteration is declarative (V bounds), the runtime loops |
| 2 | AST | PASS | local |  | - |
| 2 | RUFF | PASS | local | ruff 0.17.6 | - |
| 2 | BLACK | PASS | local | black, 26.10.1 (compiled: yes) | - |
| 2 | MYPY | PASS | local | mypy 2.4.1 (compiled: yes) | - |
| 2 | BANDIT | PASS | local | bandit 1.9.4 | - |
| 2 | IMPORT_RESOLUTION | PASS | local | python 3.11.9 + fastmcp | - |
| 2 | CLAMAV | PASS | simulated | ClamAV (clamd INSTREAM) is not available to the sample gener | - |

**Loop spec** (`loop_spec.json`)

| Bound | Value | Identifiers |
|---|---|---|
| max_iterations | 2 |  |
| budget_ms | 2000 |  |
| success_gate | `payout_valid == True AND within_authority == True` | payout_valid, within_authority |
| no_op_condition | `approved_amount <= 0` | approved_amount |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| standard_payout_minus_excess | {"claim_id": "CLM-240117", "approved_amount": 3200.0} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| above_handler_authority_escalates | {"claim_id": "CLM-240131", "approved_amount": 8800.0} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| capped_at_policy_limit | {"claim_id": "CLM-240132", "approved_amount": 6900.0} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| nothing_approved_noop | {"claim_id": "CLM-240133", "approved_amount": 0.0} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "total_excess": 350.0,
      "policy_limit": 14800.0,
      "handler_authority": 5000.0
    },
    "action_output": {
      "payout_status": "CALCULATED",
      "payout_amount": 2850.0,
      "payout_valid": true,
      "within_authority": true,
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "payout_valid": true,
      "within_authority": true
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
"""Action tool for Sub-Skill MS03.2_Payout_Calculator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "calculate_payout"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def calculate_payout(
    claim_id: str,
    approved_amount: float,
) -> dict[str, Any]:
    """Apply the compulsory and voluntary excess and the policy limit to the approved amount.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, payout_amount,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    limit = float(current.policy_limit or 0)
    payout = round(min(max(approved_amount - float(current.total_excess or 0), 0.0), limit), 2)
    payout_valid = 0 <= payout <= limit
    within_authority = payout <= float(current.handler_authority or 0)
    decision = "CALCULATED" if payout_valid and within_authority else "REFER"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        payout_amount=payout,
        decision=decision,
    )
    return {
        "payout_status": decision,
        "payout_amount": payout,
        "payout_valid": payout_valid,
        "within_authority": within_authority,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS03.2_Payout_Calculator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_payout_limits"
GATE_OUTPUTS: tuple[str, ...] = (
    "payout_valid",
    "within_authority",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_payout_limits(
    claim_id: str,
    approved_amount: float,
) -> dict[str, Any]:
    """Programmatically evaluate payout_valid == True AND within_authority == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    limit = float(current.policy_limit or 0)
    payout = min(max(approved_amount - float(current.total_excess or 0), 0.0), limit)
    return {
        "payout_valid": 0 <= payout <= limit,
        "within_authority": payout <= float(current.handler_authority or 0),
    }
    # <<< LLM_BODY:check
```

</details>

**Correction cycle**

Attempt 1 failed: AST_NO_MANUAL_LOOP while loop in a tool body: iteration is declarative (V bounds), the runtime loops. `sbam-corrector` returned: new action body without manual loop; payout clamped with min/max.

```diff
--- attempt-1/action_tool.py
+++ attempt-2/action_tool.py
@@ -28,22 +28,22 @@
     current: state.FreshState = state.read(claim_id)  # noqa: F841
     # >>> LLM_BODY:action
     iteration_pass = int(current.prior_passes or 0) + 1
-    payout = approved_amount - float(current.total_excess or 0)
-    attempts = 0
-    while payout > float(current.policy_limit or 0) and attempts < 3:
-        payout = float(current.policy_limit or 0)
-        attempts += 1
+    limit = float(current.policy_limit or 0)
+    payout = round(min(max(approved_amount - float(current.total_excess or 0), 0.0), limit), 2)
+    payout_valid = 0 <= payout <= limit
+    within_authority = payout <= float(current.handler_authority or 0)
+    decision = "CALCULATED" if payout_valid and within_authority else "REFER"
     state_handoff.append(
         iteration_pass=iteration_pass,
         claim_id=claim_id,
         payout_amount=payout,
-        decision="CALCULATED",
+        decision=decision,
     )
     return {
-        "payout_status": "CALCULATED",
+        "payout_status": decision,
         "payout_amount": payout,
-        "payout_valid": True,
-        "within_authority": True,
+        "payout_valid": payout_valid,
+        "within_authority": within_authority,
         "state_handoff_id": f"{claim_id}:{iteration_pass}",
     }
     # <<< LLM_BODY:action
```

Certification `fbd050af-b4dc-7bdf-85e7-d73d39e21e41`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=ad1de5548615abdc2380a6268e4292f4a86493895734b65bffc04d8e68c678b0, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS03.3_Adjuster_Assignment_Router

Temporal `build-5ad00e93-5b8d-7194-8cba-5b2a7221b73f-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:34732706098540ece8021c684a3a82ce0df240d45a852cb2c7c2d3c2a0fa7d9e` · bundle `3437787f3767d196…` · template fastmcp-loopy 1.0.1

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
| success_gate | `has_capacity == True AND skill_match == True` | has_capacity, skill_match |
| no_op_condition | `complexity == 'STANDARD'` | complexity |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| injury_claim_to_injury_adjuster | {"claim_id": "CLM-240134", "complexity": "INJURY"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| capacity_frees_on_pass_3 | {"claim_id": "CLM-240135", "complexity": "TOTAL_LOSS"} | SUCCESS in 3 | SUCCESS | 3 | 3 | PASS |
| no_siu_skill_escalates | {"claim_id": "CLM-240136", "complexity": "SIU"} | ESCALATED | ESCALATED | 3 | 3 | PASS |
| standard_claim_noop | {"claim_id": "CLM-240117", "complexity": "STANDARD"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/3]",
    "fresh_state": {
      "prior_passes": 0,
      "candidate_id": "ADJ-017",
      "candidate_load": 21,
      "candidate_skills": "STANDARD,INJURY"
    },
    "action_output": {
      "assignment_status": "ASSIGNED",
      "adjuster_id": "ADJ-017",
      "has_capacity": true,
      "skill_match": true,
      "state_handoff_id": "CLM-240134:1"
    },
    "check_output": {
      "has_capacity": true,
      "skill_match": true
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
"""Action tool for Sub-Skill MS03.3_Adjuster_Assignment_Router.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "assign_adjuster"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def assign_adjuster(
    claim_id: str,
    complexity: Literal["STANDARD", "TOTAL_LOSS", "INJURY", "SIU"],
) -> dict[str, Any]:
    """Read the best adjuster candidate and their open-case load and assign the claim.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, adjuster_id,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    skills = str(current.candidate_skills or "").split(",")
    has_capacity = int(current.candidate_load or 0) < int(state.PARAMETERS["max_open_cases"])
    skill_match = complexity in skills
    adjuster = str(current.candidate_id or "")
    decision = "ASSIGNED" if has_capacity and skill_match else "UNASSIGNED"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        adjuster_id=adjuster,
        decision=decision,
    )
    return {
        "assignment_status": decision,
        "adjuster_id": adjuster,
        "has_capacity": has_capacity,
        "skill_match": skill_match,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS03.3_Adjuster_Assignment_Router.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_adjuster_fit"
GATE_OUTPUTS: tuple[str, ...] = (
    "has_capacity",
    "skill_match",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_adjuster_fit(
    claim_id: str,
    complexity: Literal["STANDARD", "TOTAL_LOSS", "INJURY", "SIU"],
) -> dict[str, Any]:
    """Programmatically evaluate has_capacity == True AND skill_match == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    skills = str(current.candidate_skills or "").split(",")
    return {
        "has_capacity": int(current.candidate_load or 0) < int(state.PARAMETERS["max_open_cases"]),
        "skill_match": complexity in skills,
    }
    # <<< LLM_BODY:check
```

</details>

Certification `68612af6-a71c-771c-847c-8039b453bbb1`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=3437787f3767d196eb9d1faf399fc7f47cfb865932ab6aee20ef3938c4d239fa, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS04.1_Settlement_Payment_Instructor

Temporal `build-3aaf6298-ac58-7717-8dfd-23efb0530236-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:34c2d4326f1e55fd1c7989a713d248cf745bb8e38fc08e5cbc845d18f8209a57` · bundle `3cb509166921795b…` · template fastmcp-loopy 1.0.1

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
| budget_ms | 5000 |  |
| success_gate | `payee_ok == True AND amount_matches == True` | amount_matches, payee_ok |
| no_op_condition | `existing_instructions > 0` | existing_instructions |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| verified_repairer_payment | {"claim_id": "CLM-240117", "payout_amount": 2850.0, "payee_type": "REPAIRER"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| unverified_payee_escalates | {"claim_id": "CLM-240137", "payout_amount": 1200.0, "payee_type": "CLAIMANT"} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| amount_mismatch_escalates | {"claim_id": "CLM-240138", "payout_amount": 1900.0, "payee_type": "CLAIMANT"} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| already_instructed_noop | {"claim_id": "CLM-240100", "payout_amount": 800.0, "payee_type": "CLAIMANT"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "approved_payout": 2850.0,
      "payee_verified": true,
      "existing_instructions": 0
    },
    "action_output": {
      "instruction_status": "ISSUED",
      "payee_ok": true,
      "amount_matches": true,
      "instruction_ref": "PAY-CLM-240117-REP",
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "payee_ok": true,
      "amount_matches": true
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
"""Action tool for Sub-Skill MS04.1_Settlement_Payment_Instructor.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "issue_payment_instruction"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def issue_payment_instruction(
    claim_id: str,
    payout_amount: float,
    payee_type: Literal["CLAIMANT", "REPAIRER"],
) -> dict[str, Any]:
    """Build the payment instruction for the approved payout and the verified payee.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, instruction_ref,
    decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    payee_ok = bool(current.payee_verified)
    amount_matches = abs(payout_amount - float(current.approved_payout or 0)) < 0.01
    ref = f"PAY-{claim_id}-{payee_type[:3]}"
    decision = "ISSUED" if payee_ok and amount_matches else "HELD"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        instruction_ref=ref,
        decision=decision,
    )
    return {
        "instruction_status": decision,
        "payee_ok": payee_ok,
        "amount_matches": amount_matches,
        "instruction_ref": ref,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS04.1_Settlement_Payment_Instructor.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_payment_instruction"
GATE_OUTPUTS: tuple[str, ...] = (
    "payee_ok",
    "amount_matches",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_payment_instruction(
    claim_id: str,
    payout_amount: float,
    payee_type: Literal["CLAIMANT", "REPAIRER"],
) -> dict[str, Any]:
    """Programmatically evaluate payee_verified == True AND amount_matches == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    return {
        "payee_ok": bool(current.payee_verified),
        "amount_matches": abs(payout_amount - float(current.approved_payout or 0)) < 0.01,
    }
    # <<< LLM_BODY:check
```

</details>

Certification `93004ab6-9eab-723c-847f-d72e1021b423`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=3cb509166921795ba7e592d55fc066455d891a103d7d2f17be9b6eb69473f717, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS04.2_Claimant_Notification_Dispatcher

Temporal `build-911b31c6-f651-7574-80a8-2e2f2a51a2d6-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:5d02e55be5d7cb709495107e5b2f78c82bb04b3138a8deb2a144e8c059921e5c` · bundle `8db7f47817a024b3…` · template fastmcp-loopy 1.0.1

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
| budget_ms | 2000 |  |
| success_gate | `consent_ok == True AND template_ok == True` | consent_ok, template_ok |
| no_op_condition | `claim_status == 'REFERRED'` | claim_status |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| settled_email_with_consent | {"claim_id": "CLM-240117", "claim_status": "SETTLED"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| sms_without_consent_escalates | {"claim_id": "CLM-240139", "claim_status": "ACCEPTED"} | ESCALATED | ESCALATED | 3 | 3 | PASS |
| template_approved_by_pass_2 | {"claim_id": "CLM-240140", "claim_status": "DECLINED"} | SUCCESS in 2 | SUCCESS | 2 | 2 | PASS |
| siu_referral_not_disclosed_noop | {"claim_id": "CLM-240123", "claim_status": "REFERRED"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/3]",
    "fresh_state": {
      "prior_passes": 0,
      "preferred_channel": "EMAIL",
      "channel_consent": true,
      "approved_templates": "ACCEPTED,SETTLED,DECLINED"
    },
    "action_output": {
      "dispatch_status": "SENT",
      "channel": "EMAIL",
      "consent_ok": true,
      "template_ok": true,
      "state_handoff_id": "CLM-240117:1"
    },
    "check_output": {
      "consent_ok": true,
      "template_ok": true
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
"""Action tool for Sub-Skill MS04.2_Claimant_Notification_Dispatcher.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "dispatch_claimant_update"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def dispatch_claimant_update(
    claim_id: str,
    claim_status: Literal["ACCEPTED", "REFERRED", "SETTLED", "DECLINED"],
) -> dict[str, Any]:
    """Pick the consented channel and render the approved template for the claim status.

    Must call state_handoff.append(...) with: iteration_pass, claim_id, channel, decision.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    channel = str(current.preferred_channel or "POST")
    consent_ok = bool(current.channel_consent) or channel == "POST"
    template_ok = claim_status in str(current.approved_templates or "").split(",")
    decision = "SENT" if consent_ok and template_ok else "NOT_SENT"
    state_handoff.append(
        iteration_pass=iteration_pass,
        claim_id=claim_id,
        channel=channel,
        decision=decision,
    )
    return {
        "dispatch_status": decision,
        "channel": channel,
        "consent_ok": consent_ok,
        "template_ok": template_ok,
        "state_handoff_id": f"{claim_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS04.2_Claimant_Notification_Dispatcher.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_notification_compliance"
GATE_OUTPUTS: tuple[str, ...] = (
    "consent_ok",
    "template_ok",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_notification_compliance(
    claim_id: str,
    claim_status: Literal["ACCEPTED", "REFERRED", "SETTLED", "DECLINED"],
) -> dict[str, Any]:
    """Programmatically evaluate consent_ok == True AND template_ok == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(claim_id)  # noqa: F841
    # >>> LLM_BODY:check
    channel = str(current.preferred_channel or "POST")
    return {
        "consent_ok": bool(current.channel_consent) or channel == "POST",
        "template_ok": claim_status in str(current.approved_templates or "").split(","),
    }
    # <<< LLM_BODY:check
```

</details>

Certification `0986f515-1f6b-76da-86a9-cd7954eb9266`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=8db7f47817a024b3fa4f734b0e9b372a3f9134761a3ba3975fe5b1dd5899ec3f, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

## 8. Certification and version

| Level | Subject | State | Checks |
|---|---|---|---|
| MACRO_SKILL | MS01_Claim_Intake | CERTIFIED | {"all_sub_skills_certified": true, "intra_macro_links_resolve": true} |
| MACRO_SKILL | MS02_Fraud_Screening | CERTIFIED | {"all_sub_skills_certified": true, "intra_macro_links_resolve": true} |
| MACRO_SKILL | MS03_Claim_Adjudication | CERTIFIED | {"all_sub_skills_certified": true, "intra_macro_links_resolve": true} |
| MACRO_SKILL | MS04_Settlement_and_Communication | CERTIFIED | {"all_sub_skills_certified": true, "intra_macro_links_resolve": true} |
| WORKFLOW | wf-p3h-001 | CERTIFIED -> FROZEN | {"every_macro_certified": true, "dag_complete_no_cycles": true, "interface_compatibility": true, "schema_sql_applies_and_has_all_tables": "parsed by generator; apply on ephemeral PostgreSQL happens in SBAM", "workflow_manifest_hashed": "sha256:5f5949f93f5e99db0c0279748e5a735a3d410cf41b74f12e8db6ec981ca06c42"} |

Freeze order: files → read-only → DB transaction (certification + version + is_frozen + lifecycle APPROVED) → read-back hash verification.

Version 1.0.0 (MAJOR.0.PATCH (C-32)); next on a new approved SOW: 2.0.0; next on a same-SOW rebuild: 1.0.1.

## 9. Export package

`output/07_export_package/export_wf-p3h-001_1.0.0.zip`: deterministic zip (sorted entries, fixed timestamps, `CHECKSUMS.sha256` last). Same files unpacked in `wf-p3h-001_1.0.0/`.

| File | Bytes | SHA-256 |
|---|---|---|
| .env.example | 180 | b7170ef8927fd034db849cda206226cb05b3c58ffbcb66d6430dc28fc04a9f04 |
| evidence_index.json | 2969 | d5071d3bc47e3d96db24f9410032f973e99466fbfd2c72c4250340be145ab1f4 |
| image.json | 310 | 86729505a84005636a60d40d7fae135d91fff06248aa97cec1620fc29687caa9 |
| sbom.cdx.json | 614 | b19ebe389510436810aa1d55d5b60edac11c3ea039f2489a86decf4e0d373530 |
| schema.sql | 7373 | 27ac564cd3ee1d3e99849999226080a2549968c5095e2d045d677d8a21d6363e |
| skills/MS01.1_FNOL_Intake_Validator/code/action_tool.py | 1626 | d9a4536b751c5172fe09a1cec15399d38b73884a291797a7c43d1a46d231be4a |
| skills/MS01.1_FNOL_Intake_Validator/code/check_tool.py | 1238 | 3e044b2414c971033b05d6fd24c5deaf9a20c768d3395d7474337fb4dbad0bfd |
| skills/MS01.1_FNOL_Intake_Validator/code/models.py | 972 | ff36b7f9c57093f8c8ec1ab4b63fadbcd8e523a1af5df645811e611d818324a6 |
| skills/MS01.1_FNOL_Intake_Validator/code/server.py | 1513 | 88a4fc88b85738cd6a2bc5eda1f0be655b282442a54a7bb3ab9aa3bbfa812c8a |
| skills/MS01.1_FNOL_Intake_Validator/code/state.py | 2073 | de1290ea2db5255a8d0cafa18edbbdc9cba57ad116d3b22c79899868a8ebf697 |
| skills/MS01.1_FNOL_Intake_Validator/code/state_handoff.py | 1449 | 23ea1ada97c778af962abcaa471919f650d0be2883f54575ce39ffbe85c4798f |
| skills/MS01.1_FNOL_Intake_Validator/loop_spec.json | 753 | 421bf1fa29934cf6f0665619599f8cb743b17f7d9e8cb0c5ad19633e1af2017c |
| skills/MS01.1_FNOL_Intake_Validator/manifest.json | 12989 | 8215031741515432d4fd8edea41c9ce808c5beb8189dd28b04fbcee8bc8c9b05 |
| skills/MS01.2_Policy_Coverage_Verifier/code/action_tool.py | 1709 | 8825b857c2f668b71bc2617c18eb4318aa1a3bb70412a6fa2dcd4f66561cb205 |
| skills/MS01.2_Policy_Coverage_Verifier/code/check_tool.py | 1236 | 03e3d53f6e83dbd2a1630a43fe5ea7c58e20e233ab2cecfa400e8ba9bdc65a5b |
| skills/MS01.2_Policy_Coverage_Verifier/code/models.py | 942 | 041e5b4ae4576ff96d4d127a21cd453a793eff12f040481e7b2aedf4837137f4 |
| skills/MS01.2_Policy_Coverage_Verifier/code/server.py | 1351 | fc3f2661b837d3bae9f23e1e0c3c4c739001e2436936db2d93f4bb1159db35bd |
| skills/MS01.2_Policy_Coverage_Verifier/code/state.py | 2269 | 1c64dc3223b27d501d3672c74964dafcb92bda2b8e49897ec6457d3245ab2174 |
| skills/MS01.2_Policy_Coverage_Verifier/code/state_handoff.py | 1461 | 4b9f0239b6502e4f58485cfe014c40b99c483896586cedb21e900033ff35f498 |
| skills/MS01.2_Policy_Coverage_Verifier/loop_spec.json | 739 | 63cd922fb2d76dfabb68527bab7b7516a610665bce9b38599798c5236e4d947e |
| skills/MS01.2_Policy_Coverage_Verifier/manifest.json | 12322 | 45d26fbbfd2a2887a6a1d9be283158a4851ed33f938fbfaa04090e67c94ec1cf |
| skills/MS02.1_Fraud_Rule_Scorer/code/action_tool.py | 1589 | 0882c4b414f2231bd09d0d8a2fda360ba70bf497962ee9a378ed676ca3981c1e |
| skills/MS02.1_Fraud_Rule_Scorer/code/check_tool.py | 1252 | e21bf66df89f4dea39879e96234d42ea1a1c35bb60a36f01371033738b1e8b85 |
| skills/MS02.1_Fraud_Rule_Scorer/code/models.py | 879 | 8a6b2fc04fd74109655eba98cd77530d60580eb5bbc5c685c9e8280aa9e20ee6 |
| skills/MS02.1_Fraud_Rule_Scorer/code/server.py | 1220 | f7b675ed76fb13661802dcac3588b213c91937bebefa83d35feada9d6780caea |
| skills/MS02.1_Fraud_Rule_Scorer/code/state.py | 2210 | 495df3e93641c1d40c55c25c380a1fc0621d3ea9ec8570cb55473573752e35d3 |
| skills/MS02.1_Fraud_Rule_Scorer/code/state_handoff.py | 1433 | a7986a650561f37fc7de294bd5fa374931bfbe18ac7177eaf761971487eab02c |
| skills/MS02.1_Fraud_Rule_Scorer/loop_spec.json | 879 | 63c3dbc920e146e779590b7f3ae61d3149b2d3c0c40d12ad44dd79b35e60a85b |
| skills/MS02.1_Fraud_Rule_Scorer/manifest.json | 12854 | 12b6be1be27d4793fe6957ea86daf91d3cac49953f9e18e7f17a81c1ac8d365a |
| skills/MS02.2_Duplicate_Claim_Detector/code/action_tool.py | 1333 | b293f0f0c680393040822efb8fa505c4973ad15cc3249a5ee4679f51da85bbb7 |
| skills/MS02.2_Duplicate_Claim_Detector/code/check_tool.py | 1070 | 240c4f71842d114e752294d1f299aa575b6f82fdd5af64b243761fc3cf84dd70 |
| skills/MS02.2_Duplicate_Claim_Detector/code/models.py | 867 | 74e873a763f37a69f5273b74bb16140e278a668db99a1971d35e7b12c6472571 |
| skills/MS02.2_Duplicate_Claim_Detector/code/server.py | 1196 | 0a92be62e86501da288875a27b05398cbb2899283ca005426061da345821f036 |
| skills/MS02.2_Duplicate_Claim_Detector/code/state.py | 2001 | c90540e8258494e9ea446ef97ec318e9022a41ac15f6511264025194be24c964 |
| skills/MS02.2_Duplicate_Claim_Detector/code/state_handoff.py | 1459 | 19c29a4d48dc6039fc4da42ded10312e476794835cfbae9d7b5833eba06adf75 |
| skills/MS02.2_Duplicate_Claim_Detector/loop_spec.json | 902 | 16fa6830f5c0b7d492dc31b203ddfa6a7195bc3e3decc9b8279ca2aa3eb940a4 |
| skills/MS02.2_Duplicate_Claim_Detector/manifest.json | 12205 | f10ddf6d0df73f6705ab8622257848ee8d160da8f56dad9c782b4fc2ff731c4a |
| skills/MS03.1_Damage_Estimate_Validator/code/action_tool.py | 1710 | 109224d777af42d496fb75f3cae5a1f0e1affa0e56faafd07e9db03d50515c55 |
| skills/MS03.1_Damage_Estimate_Validator/code/check_tool.py | 1331 | c130c84d9cdde601b56e059a59eedd58ea833cdb7e1fa159052baf014d3ab801 |
| skills/MS03.1_Damage_Estimate_Validator/code/models.py | 923 | 54610bc595cc6747da0d90b227edfcda17e79d5cd5adee192fea569053efaa2c |
| skills/MS03.1_Damage_Estimate_Validator/code/server.py | 1266 | be0d5f6d74fe1a042faecc49f434ea665f0de137feef539012a0fa31c9859647 |
| skills/MS03.1_Damage_Estimate_Validator/code/state.py | 2156 | 2be582a76d3c7c9ab13f10aeaaa18241b36eb9b0d08298b54dbadf0bf3d9170d |
| skills/MS03.1_Damage_Estimate_Validator/code/state_handoff.py | 1459 | 9801ea8387f2319620e6316c7e640331004da6e6b747f5e37919bf807ca7affc |
| skills/MS03.1_Damage_Estimate_Validator/loop_spec.json | 763 | d165888d9093f530b68b42857f4788c66b63d9c638e762635a70395548fa471d |
| skills/MS03.1_Damage_Estimate_Validator/manifest.json | 12861 | 27b4d9d79fadc3493f158317c16e305b40832f13a6514b8d83e3ca9d39c93706 |
| skills/MS03.2_Payout_Calculator/code/action_tool.py | 1545 | 225b4e8e8de425933258476a485bb3e89d63363a9be986562cc73ef56dc86a08 |
| skills/MS03.2_Payout_Calculator/code/check_tool.py | 1162 | 9552058387e1db3562af60f35d91bedb66e4bc810f6cd728c1cbe0fbf14a430c |
| skills/MS03.2_Payout_Calculator/code/models.py | 858 | f37a272cf8b4aa0c94c65b43eedd98b9a6f16b7cb8a57dccb4fdd393ec6162db |
| skills/MS03.2_Payout_Calculator/code/server.py | 1096 | 84c14beb2ceb1e613c515c5e843e161742553b371decffaed5e558fd162a48a1 |
| skills/MS03.2_Payout_Calculator/code/state.py | 2282 | 696f1c369ec9b3d73f4edf842eaec618831a2372947fa4a06ed9b30453706e37 |
| skills/MS03.2_Payout_Calculator/code/state_handoff.py | 1441 | d9c25e9830e35cd462bf5aac997e857b14427f3145f10cdfe39b3d2b08553e28 |
| skills/MS03.2_Payout_Calculator/loop_spec.json | 739 | dc22b2c80a12482f3beea9b644d3700d84af1a4a139abdbe4fcf5f442418c79c |
| skills/MS03.2_Payout_Calculator/manifest.json | 12336 | 42444929127528b8e95603b72e696a9e9f47769115de7a12876b4adbd3bc81b7 |
| skills/MS03.3_Adjuster_Assignment_Router/code/action_tool.py | 1572 | 12cd90dcbdfd947a2dfa1125ae72703789805e3e408ca4421750f21b80a247ae |
| skills/MS03.3_Adjuster_Assignment_Router/code/check_tool.py | 1159 | 1be6f4272375223e2494414b11c7f4ab30f1ffb7cfaef494beab11591107dc41 |
| skills/MS03.3_Adjuster_Assignment_Router/code/models.py | 905 | eebb6086e48d55997ed337e9e4e8aedf8bee868531d4bb25be87bf613420714b |
| skills/MS03.3_Adjuster_Assignment_Router/code/server.py | 1175 | e11023fe70237a705d1b1435c39dc418173f887f5376aad27943f166d3dced35 |
| skills/MS03.3_Adjuster_Assignment_Router/code/state.py | 2347 | c7b6e1ac451c83742fd2aee4fd4a57f317ff9b249624f58ea33011d04d8da86b |
| skills/MS03.3_Adjuster_Assignment_Router/code/state_handoff.py | 1467 | 3bd11ab302fccdeb5ea344475ed342efa4005b979f72a17f29657f70d70730fd |
| skills/MS03.3_Adjuster_Assignment_Router/loop_spec.json | 727 | 1238698f0d219b4d53191c320c8c6574c6eda5976e30e04eb3a99b71e21cbea0 |
| skills/MS03.3_Adjuster_Assignment_Router/manifest.json | 12557 | 767a9be3a106f084b78c108f301ce9844d75f002acf4f90944212bba1e1575b9 |
| skills/MS04.1_Settlement_Payment_Instructor/code/action_tool.py | 1526 | 3fb7e1acc9522d9309dc6ff04a17872ee4ee5455b56fd988c5a259210d1769cd |
| skills/MS04.1_Settlement_Payment_Instructor/code/check_tool.py | 1123 | b80da527f4f78c370c56d765a91e1f79647a507110ad5758dc3562ad43ce2557 |
| skills/MS04.1_Settlement_Payment_Instructor/code/models.py | 910 | b3c133cbf3355af0457cc778aa92229347b6de3fb49a34bdf9d568a1c7d00091 |
| skills/MS04.1_Settlement_Payment_Instructor/code/server.py | 1337 | fa17567f413929061fe171eb9e08d85896ab3a310b163bf8cfbf844f4f0c860f |
| skills/MS04.1_Settlement_Payment_Instructor/code/state.py | 2182 | cfb8897574ace214bc5663ab4f44b509b9c765847462ebb5dd6e1d44f02be84d |
| skills/MS04.1_Settlement_Payment_Instructor/code/state_handoff.py | 1489 | 2ea0af4f14baee46f3f9410b4e299105c7324dcb050fe85a9ba3bbf9f072e40b |
| skills/MS04.1_Settlement_Payment_Instructor/loop_spec.json | 737 | f3747193059224d478fbd2f26fffc882d68c5ad324f6cc8151793d8c90ac6620 |
| skills/MS04.1_Settlement_Payment_Instructor/manifest.json | 12813 | 175bf2572355110151e5dfc81d083c4e24ae0bfc10ea4bf282a9f5f429de2f42 |
| skills/MS04.2_Claimant_Notification_Dispatcher/code/action_tool.py | 1538 | e72ab7a4b52ee6015f0c40260d7acbd93289b197547a0c073bf50bf94952dfc8 |
| skills/MS04.2_Claimant_Notification_Dispatcher/code/check_tool.py | 1202 | d242f71733568c1a29a88175b58200ee3061a3eb22b34ab66a11d3ef6762c81a |
| skills/MS04.2_Claimant_Notification_Dispatcher/code/models.py | 931 | 9d25c2aa695fba2861500748986666afabf14f916850ababbcd7e812a98e70dd |
| skills/MS04.2_Claimant_Notification_Dispatcher/code/server.py | 1287 | d6eb38d26f92ffb291263abf4dc863af254a818744dd9cb51e0940115aa71688 |
| skills/MS04.2_Claimant_Notification_Dispatcher/code/state.py | 2309 | d4265e2076ffac02d33b1ded75592836fb059b703b2e4a7a259464f7003d2467 |
| skills/MS04.2_Claimant_Notification_Dispatcher/code/state_handoff.py | 1467 | 42edb4f996b53fe61af0ec8c032493c55284afae3fc9502de29d7065cca485e2 |
| skills/MS04.2_Claimant_Notification_Dispatcher/loop_spec.json | 727 | 72489129150aae2b5e4430ef2795347580983375682e3118f98d20b96665b0e5 |
| skills/MS04.2_Claimant_Notification_Dispatcher/manifest.json | 12668 | 78bd63e00481888e5640aab77bbe63be603daa517b314e16115fd473cbc75f73 |
| tools.json | 18953 | 0abb9e5bb375f6408113c3ca666e4a1ff37dd0b525aeef8fb99c0545c4a38f0e |
| ui_bundle.json | 227 | 6ab52ed270414f241f3c4f9e5935a26af88dcbbba90340b1569977026cc11b32 |
| workflow_manifest.json | 20937 | 7f048907e27a4a2e653052e8486ebd7719ff3fad31a92c8472c450a3de8f7300 |

**Workflow MCP server**

`wf_motor_claims_adjudication_platform` v1.0.0, image `sha256:3f96ffe47150edb2…`

| Tool | Sub-Skill | Role | Inputs |
|---|---|---|---|
| MS01_1__action | MS01.1_FNOL_Intake_Validator | action | claim_id, loss_type, policy_number, reporting_delay_days |
| MS01_1__check | MS01.1_FNOL_Intake_Validator | check | claim_id, loss_type, policy_number, reporting_delay_days |
| MS01_2__action | MS01.2_Policy_Coverage_Verifier | action | claim_id, loss_type, policy_number |
| MS01_2__check | MS01.2_Policy_Coverage_Verifier | check | claim_id, loss_type, policy_number |
| MS02_1__action | MS02.1_Fraud_Rule_Scorer | action | claim_id, claimed_amount, policy_age_days |
| MS02_1__check | MS02.1_Fraud_Rule_Scorer | check | claim_id, claimed_amount, policy_age_days |
| MS02_2__action | MS02.2_Duplicate_Claim_Detector | action | claim_id, vehicle_registration |
| MS02_2__check | MS02.2_Duplicate_Claim_Detector | check | claim_id, vehicle_registration |
| MS03_1__action | MS03.1_Damage_Estimate_Validator | action | claim_id, estimate_amount, labour_rate |
| MS03_1__check | MS03.1_Damage_Estimate_Validator | check | claim_id, estimate_amount, labour_rate |
| MS03_2__action | MS03.2_Payout_Calculator | action | approved_amount, claim_id |
| MS03_2__check | MS03.2_Payout_Calculator | check | approved_amount, claim_id |
| MS03_3__action | MS03.3_Adjuster_Assignment_Router | action | claim_id, complexity |
| MS03_3__check | MS03.3_Adjuster_Assignment_Router | check | claim_id, complexity |
| MS04_1__action | MS04.1_Settlement_Payment_Instructor | action | claim_id, payee_type, payout_amount |
| MS04_1__check | MS04.1_Settlement_Payment_Instructor | check | claim_id, payee_type, payout_amount |
| MS04_2__action | MS04.2_Claimant_Notification_Dispatcher | action | claim_id, claim_status |
| MS04_2__check | MS04.2_Claimant_Notification_Dispatcher | check | claim_id, claim_status |

<details><summary><code>schema.sql</code></summary>

```sql
-- Workflow schema.sql (TD §12.6): every table in every Sub-Skill's v_variables.tables.
-- Workflow wf-p3h-001 · Aurelia Mutual Insurance

CREATE OR REPLACE FUNCTION sbam_reject_handoff_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'state handoff tables are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS policies (
    policy_number TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    premium_status TEXT NOT NULL,
    covered_perils TEXT NOT NULL,
    compulsory_excess NUMERIC(10, 2) NOT NULL,
    voluntary_excess NUMERIC(10, 2) NOT NULL DEFAULT 0,
    vehicle_limit NUMERIC(12, 2) NOT NULL,
    inception_date DATE NOT NULL
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    policy_number TEXT NOT NULL REFERENCES policies (policy_number),
    claimant_id TEXT NOT NULL,
    vehicle_registration TEXT NOT NULL,
    loss_date DATE NOT NULL,
    loss_type TEXT NOT NULL,
    region TEXT NOT NULL,
    repairer_id TEXT,
    handler_id TEXT,
    adjuster_id TEXT,
    payee_id TEXT,
    status TEXT NOT NULL DEFAULT 'NEW',
    coverage_status TEXT,
    fraud_score INTEGER,
    estimate_status TEXT,
    payout_amount NUMERIC(12, 2)
);

CREATE TABLE IF NOT EXISTS claim_fields (
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    field_name TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (claim_id, field_name)
);

CREATE TABLE IF NOT EXISTS fnol_required_fields (
    field_name TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS fraud_rules (
    rule_id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    weight INTEGER NOT NULL CHECK (weight BETWEEN 0 AND 100),
    active BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS fraud_rule_hits (
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    rule_id TEXT NOT NULL REFERENCES fraud_rules (rule_id),
    PRIMARY KEY (claim_id, rule_id)
);

CREATE TABLE IF NOT EXISTS fraud_rule_runs (
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    rule_id TEXT NOT NULL REFERENCES fraud_rules (rule_id),
    ran_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (claim_id, rule_id)
);

CREATE TABLE IF NOT EXISTS vehicles (
    registration TEXT PRIMARY KEY,
    make_model TEXT NOT NULL,
    year INTEGER NOT NULL,
    market_value NUMERIC(12, 2)
);

CREATE TABLE IF NOT EXISTS repairer_rates (
    repairer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    labour_rate NUMERIC(8, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS handlers (
    handler_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    authority_limit NUMERIC(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS adjusters (
    adjuster_id TEXT PRIMARY KEY,
    region TEXT NOT NULL,
    skills TEXT NOT NULL,
    open_cases INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS payees (
    payee_id TEXT PRIMARY KEY,
    payee_type TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    verified BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS payment_instructions (
    instruction_ref TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    amount NUMERIC(12, 2) NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS claimants (
    claimant_id TEXT PRIMARY KEY,
    preferred_channel TEXT NOT NULL CHECK (preferred_channel IN ('EMAIL', 'SMS', 'POST')),
    contact_consent BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS message_templates (
    template_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    body TEXT NOT NULL,
    approved BOOLEAN NOT NULL DEFAULT false
);

-- append-only state handoff for MS01.1_FNOL_Intake_Validator
CREATE TABLE IF NOT EXISTS fnol_intake_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER fnol_intake_handoff_append_only BEFORE UPDATE OR DELETE ON fnol_intake_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.2_Policy_Coverage_Verifier
CREATE TABLE IF NOT EXISTS coverage_check_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER coverage_check_handoff_append_only BEFORE UPDATE OR DELETE ON coverage_check_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.1_Fraud_Rule_Scorer
CREATE TABLE IF NOT EXISTS fraud_score_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER fraud_score_handoff_append_only BEFORE UPDATE OR DELETE ON fraud_score_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.2_Duplicate_Claim_Detector
CREATE TABLE IF NOT EXISTS duplicate_claim_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER duplicate_claim_handoff_append_only BEFORE UPDATE OR DELETE ON duplicate_claim_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS03.1_Damage_Estimate_Validator
CREATE TABLE IF NOT EXISTS estimate_check_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER estimate_check_handoff_append_only BEFORE UPDATE OR DELETE ON estimate_check_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS03.2_Payout_Calculator
CREATE TABLE IF NOT EXISTS payout_calc_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER payout_calc_handoff_append_only BEFORE UPDATE OR DELETE ON payout_calc_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS03.3_Adjuster_Assignment_Router
CREATE TABLE IF NOT EXISTS adjuster_assignment_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER adjuster_assignment_handoff_append_only BEFORE UPDATE OR DELETE ON adjuster_assignment_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS04.1_Settlement_Payment_Instructor
CREATE TABLE IF NOT EXISTS payment_instruction_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER payment_instruction_handoff_append_only BEFORE UPDATE OR DELETE ON payment_instruction_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS04.2_Claimant_Notification_Dispatcher
CREATE TABLE IF NOT EXISTS claimant_notification_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER claimant_notification_handoff_append_only BEFORE UPDATE OR DELETE ON claimant_notification_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();
```

</details>

<details><summary>Sample Skill Manifest: <code>skills/MS01.1_FNOL_Intake_Validator/manifest.json</code></summary>

```json
{
  "skill_metadata": {
    "macro_category": "MS01_Claim_Intake",
    "skill_id": "MS01.1_FNOL_Intake_Validator",
    "skill_name": "FNOL Intake Validator",
    "skill_type": "Deterministic_Loopy_MCP",
    "reusable": true,
    "version": "1.0.0",
    "status": "APPROVED",
    "owner": "Aurelia Mutual Insurance - Motor claims lifecycle and fraud control",
    "created_at": "2026-11-18T10:15:00Z",
    "updated_at": "2026-11-19T16:02:00Z"
  },
  "isatvon_definition": {
    "i_instructions": "Triggered by a claimant or broker submits a first notice of loss. Action: Check mandatory FNOL fields, loss date and reporting delay. Check: Verify all mandatory fields are present and the loss was reported within the policy reporting window. Bound: Allow up to 3 passes to collect missing fields, then escalate to a claims handler.",
    "s_source": {
      "required_inputs": [
        "claim_id",
        "policy_number",
        "loss_type",
        "reporting_delay_days"
      ],
      "fresh_state_parameters": [
        "prior_passes",
        "missing_fields",
        "claim_status"
      ]
    },
    "a_automation": {
      "orchestration_layer": "BuLLM_DMR",
      "trigger_mode": "HTTP_POST_Payload_plus_Variables",
      "action_step": "Count missing mandatory fields and compute the reporting delay in days.",
      "acceptance_check": "Programmatically evaluate fields_complete == True AND reported_in_time == True.",
      "srim_metadata": "FastMCP_Execution_Engine with PostgreSQL state in claims, claim_fields, fnol_required_fields"
    },
    "t_tech_stack": {
      "execution_layer": "FastMCP",
      "action_tool": "validate_fnol_intake",
      "fixed_check_tool": "verify_fnol_completeness"
    },
    "v_variables": {
      "max_iterations": 3,
      "success_gate": "fields_complete == True AND reported_in_time == True",
      "no_op_condition": "claim_status == 'CLOSED'",
      "escalation_condition": "prior_passes >= max_iterations",
      "budget_limit": "3000ms timeout per intake cycle",
      "tables": [
        "claims",
        "claim_fields",
        "fnol_required_fields",
        "fnol_intake_handoff"
      ]
    },
    "o_outcome": {
      "json_schema": {
        "intake_status": [
          "ACCEPTED",
          "INCOMPLETE"
        ],
        "fields_complete": "boolean",
        "reported_in_time": "boolean",
        "missing_count": "integer"
      },
      "state_handoff_file": {
        "table": "fnol_intake_handoff",
        "mode": "append_only",
        "required_fields": [
          "iteration_pass",
          "claim_id",
          "missing_count",
          "decision"
        ],
        "description": "Append one row per pass: iteration_pass, claim_id, missing_count, decision."
      },
      "success_criteria": "Verify all mandatory fields are present and the loss was reported within the policy reporting window within 3 passes"
    },
    "n_notification": {
      "ui_updates": [
        "Status: Validating FNOL -> Looping [Pass 1/3]",
        "Status: FNOL accepted",
        "Status: Escalated - handler to contact claimant"
      ],
      "database_updates": [
        "Set claims.status to INTAKE_ACCEPTED or INCOMPLETE"
      ],
      "alerts": [
        "Notify the intake team lead on escalation"
      ],
      "next": "MS01.2_Policy_Coverage_Verifier"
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
      "table": "claims, claim_fields, fnol_required_fields, fnol_intake_handoff",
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
        "claim_id": {
          "type": "string"
        },
        "policy_number": {
          "type": "string"
        },
        "loss_type": {
          "type": "string",
          "enum": [
            "COLLISION",
            "THEFT",
            "FIRE",
            "WINDSCREEN",
            "VANDALISM"
          ]
        },
        "reporting_delay_days": {
          "type": "integer"
        }
      },
      "required": [
        "claim_id",
        "policy_number",
        "loss_type",
        "reporting_delay_days"
      ]
    },
    "output_schema": {
      "type": "object",
      "properties": {
        "intake_status": {
          "type": "string",
          "enum": [
            "ACCEPTED",
            "INCOMPLETE"
          ]
        },
        "fields_complete": {
          "type": "boolean"
        },
        "reported_in_time": {
          "type": "boolean"
        },
        "missing_count": {
          "type": "integer"
        },
        "state_handoff_id": {
          "type": "string"
        }
      },
      "required": []
    }
  },
  "governance": {
    "deterministic_hash": "sha256:ac8a3f8de2cd0412efb65de494457573c92a8bf31215faa0d734da9c62593105",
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
        "statement": "Triggered by a claimant or broker submits a first notice of loss. Action: Check mandatory FNOL fields, loss date and reporting delay. Check: Verify all mandatory fields are present and the loss was reported within the policy reporting window. Bound: Allow up to 3 passes to collect missing fields, then escalate to a claims handler.",
        "trigger": "A claimant or broker submits a first notice of loss",
        "action": "Check mandatory FNOL fields, loss date and reporting delay",
        "check": "Verify all mandatory fields are present and the loss was reported within the policy reporting window",
        "bound": "Allow up to 3 passes to collect missing fields, then escalate to a claims handler",
        "user_role": {
          "level": "Claims handler / senior adjuster",
          "persona": "Motor claims team member working the claim queue",
          "authority": "May settle claims up to their delegated authority; fraud referrals go to SIU"
        },
        "task": {
          "goal": "Every FNOL entering the flow is complete and reported on time",
          "method": "Bounded action with an independent fixed check (ISATVON 1.4 declarative loop)",
          "steps": [
            "Trigger: A claimant or broker submits a first notice of loss",
            "Action Step: Count missing mandatory fields and compute the reporting delay in days.",
            "Fixed Check: Programmatically evaluate fields_complete == True AND reported_in_time == True.",
            "Loop or Resolve: up to 3 passes, then success or escalation"
          ]
        },
        "context": {
          "background": "Aurelia handles 61,000 motor claims a year with 140 handlers. Average cycle time is 19 days against a 10-day target; 3.4% of paid claims are later found fraudulent; complaint volumes about slow settlement rose 22% last year.",
          "topic": "Motor claims lifecycle and fraud control",
          "history": "A 2025 FCA thematic review asked Aurelia to evidence fair-value outcomes and consistent settlement decisions."
        }
      },
      "s_source": {
        "required_inputs": [
          "claim_id",
          "policy_number",
          "loss_type",
          "reporting_delay_days"
        ],
        "fresh_state_parameters": [
          "prior_passes",
          "missing_fields",
          "claim_status"
        ]
      },
      "a_automation": {
        "orchestration_layer": "BuLLM_DMR",
        "trigger_mode": "HTTP_POST_Payload_plus_Variables",
        "action_step": "Count missing mandatory fields and compute the reporting delay in days.",
        "acceptance_check": "Programmatically evaluate fields_complete == True AND reported_in_time == True.",
        "srim_metadata": "FastMCP_Execution_Engine with PostgreSQL state in claims, claim_fields, fnol_required_fields"
      },
      "t_tech_stack": {
        "execution_layer": "FastMCP",
        "action_tool": "validate_fnol_intake",
        "fixed_check_tool": "verify_fnol_completeness",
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
        "success_gate": "fields_complete == True AND reported_in_time == True",
        "no_op_condition": "claim_status == 'CLOSED'",
        "escalation_condition": "prior_passes >= max_iterations",
        "budget_limit": "3000ms timeout per intake cycle",
        "tables": [
          "claims",
          "claim_fields",
          "fnol_required_fields",
          "fnol_intake_handoff"
        ],
        "parameters": [
          {
            "name": "max_reporting_delay_days",
            "type": "integer",
            "value": 30
          }
        ],
        "secrets": [
          "CLAIMS_CORE_API_TOKEN",
          "FRAUD_BUREAU_API_KEY"
        ]
      },
      "o_outcome": {
        "json_schema": {
          "intake_status": [
            "ACCEPTED",
            "INCOMPLETE"
          ],
          "fields_complete": "boolean",
          "reported_in_time": "boolean",
          "missing_count": "integer"
        },
        "state_handoff_file": {
          "table": "fnol_intake_handoff",
          "mode": "append_only",
          "required_fields": [
            "iteration_pass",
            "claim_id",
            "missing_count",
            "decision"
          ],
          "description": "Append one row per pass: iteration_pass, claim_id, missing_count, decision."
        },
        "success_criteria": "Verify all mandatory fields are present and the loss was reported within the policy reporting window within 3 passes"
      },
      "n_notification": {
        "ui_updates": [
          "Status: Validating FNOL -> Looping [Pass 1/3]",
          "Status: FNOL accepted",
          "Status: Escalated - handler to contact claimant"
        ],
        "database_updates": [
          "Set claims.status to INTAKE_ACCEPTED or INCOMPLETE"
        ],
        "alerts": [
          "Notify the intake team lead on escalation"
        ],
        "next": "MS01.2_Policy_Coverage_Verifier"
      }
    },
    "ids": {
      "tenant_id": "tnt-aurelia",
      "project_id": "prj-p3h-claims",
      "workflow_id": "wf-p3h-001",
      "sub_skill_id": "59d414f7-6e57-771a-865c-509c10fa4dba"
    },
    "provenance": {
      "sow_version_id": "cdacfe1c-a1b2-7f93-8707-d7232a332742",
      "sow_sha256": "6e63ad132cadd4d15b4cdeb9d8c2304b9bb93d4ed8144b7d0991b30438e3ee75",
      "approved_at": "2026-11-18T10:15:00Z",
      "approved_by": "fde.insurance@sbam.example",
      "knowledge_version_id": "5c16663d-427f-7849-8781-400ab59ef3de",
      "okf_sha256": "3ddc735d9362382759bc15df1cf7f090ce8f0e872de4d99d56f851247f3667b6",
      "master_snapshot_sha256": "408daa27032b683c49871771b687fa6fb00e64c81e0050ab4735e3491d389f7d",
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
      "schema_sql_sha256": "27ac564cd3ee1d3e99849999226080a2549968c5095e2d045d677d8a21d6363e"
    },
    "evidence": {
      "code_attempt_id": "0289b421-cd09-7559-80b7-5ee4c1e251bb",
      "bundle_sha256": "20f0134a68a089875d7b71031b2f37558ac0276ae2535f6e391618553c4521de",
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
      "test_run_id": "22fe9d23-ee57-7d9f-87d7-b8c8a5817835",
      "sandbox_run_id": "bc4f309c-a854-7e8f-86ea-d0d8756e2acc",
      "passed_cases": 4
    },
    "certification": {
      "state": "CERTIFIED",
      "certified_at": "2026-11-19T16:02:00Z",
      "reused_from": null
    }
  }
}
```

</details>
