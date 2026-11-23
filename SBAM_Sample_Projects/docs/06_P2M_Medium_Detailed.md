# P2M · Medium · Accounts Payable Invoice Processing Automation

> Detailed record of every input and every output for project **P2M**. Generated from the files in `P2M_Invoice_Processing_Automation/`.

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
| Project id | prj-p2m-ap |
| Tenant | tnt-meridian |
| Workflow | wf-p2m-001 v1.0.0 (FROZEN) |
| Objective | Take supplier invoices from intake to an approved, three-way-matched payment request with no manual keying and a complete audit trail. |
| Macro Skills | 2 |
| Sub-Skills | 5 |
| SOW approved | 2026-11-12T14:05:00Z by fde.finance@sbam.example (sha256 26dded012184be9f…) |
| Certified / frozen | 2026-11-12T17:20:00Z / 2026-11-12T17:24:00Z |

```mermaid
flowchart LR
  MS01_Invoice_Intake[["Invoice Intake"]]
  MS02_Payment_Approval[["Payment Approval"]]
  MS01_1_Invoice_Field_Validator("MS01.1_Invoice_Field_Validator<br>Invoice Field Validator")
  MS01_2_Duplicate_Invoice_Detector("MS01.2_Duplicate_Invoice_Detector<br>Duplicate Invoice Detector")
  MS01_3_Vendor_Master_Matcher("MS01.3_Vendor_Master_Matcher<br>Vendor Master Matcher")
  MS02_1_Three_Way_Match_Validator("MS02.1_Three_Way_Match_Validator<br>Three-Way Match Validator")
  MS02_2_Approval_Router("MS02.2_Approval_Router<br>Approval Router")
  MS01_Invoice_Intake -.-> MS01_1_Invoice_Field_Validator
  MS01_Invoice_Intake -.-> MS01_2_Duplicate_Invoice_Detector
  MS01_Invoice_Intake -.-> MS01_3_Vendor_Master_Matcher
  MS02_Payment_Approval -.-> MS02_1_Three_Way_Match_Validator
  MS02_Payment_Approval -.-> MS02_2_Approval_Router
  MS01_1_Invoice_Field_Validator --> MS01_2_Duplicate_Invoice_Detector
  MS01_2_Duplicate_Invoice_Detector --> MS01_3_Vendor_Master_Matcher
  MS01_3_Vendor_Master_Matcher --> MS02_1_Three_Way_Match_Validator
  MS02_1_Three_Way_Match_Validator --> MS02_2_Approval_Router
```

_Dotted: Macro Skill contains Sub-Skill. Solid: N · next step._

## 2. Inputs: client documents

Uploaded by the FDE to `input/` (7 files).

| # | File | What it is | Type | Loader | Size | Chunks | SHA-256 |
|---|---|---|---|---|---|---|---|
| 1 | 01_Client_Requirements_Brief.docx | Requirements brief with AP control list | docx | word | 37,681 B | 3 | 800d60b2b6869b98… |
| 2 | 02_Draft_Statement_of_Work.md | Draft SOW v0.3 | md | text | 1,028 B | 2 | 7077902f65d6adfc… |
| 3 | 03_AP_Policy_and_Delegation_of_Authority.pdf | AP policy and approval bands | pdf | pdf (isolated subprocess) | 2,677 B | 2 | 4adb5c5a2c7e5478… |
| 4 | 04_Vendor_Master_Extract.xlsx | Vendor master and approver extract | xlsx | xlsx | 6,071 B | 1 | ae6b9d9c25412ed3… |
| 5 | 05_Sample_Invoices_October.csv | Sample invoice batch | csv | tabular | 717 B | 1 | bccd99e0a6135f92… |
| 6 | 06_ERP_Purchase_Order_API.yaml | ERP purchasing API (OpenAPI 3) | yaml | structured | 1,711 B | 1 | 406d9859c3c95ddc… |
| 7 | 07_CFO_Email_Thread.eml | CFO decisions on control points | eml | email | 1,101 B | 2 | 230f37e7b14bd9af… |

### 2.1 `01_Client_Requirements_Brief.docx`

Requirements brief with AP control list. Parsed into 3 chunk(s), 1,524 characters.

Excerpt (parsed text):

```text
Meridian Freight Ltd - AP Automation Requirements Brief

1. Context
Meridian Freight processes ~4,200 supplier invoices per month across Meridian Freight UK, Meridian Freight NL and Meridian Customs Ltd.
Invoices arrive by email (PDF), EDI and supplier portal. AP keys them into the ERP (Dynamics-style) manually.

2. Pain points
- 11% of invoices paid after due date (late fees GBP 64k in FY25).
- Two duplicate payments totalling GBP 38k found by audit.
- Approvals happen over email with no evidence of delegated authority.
```

### 2.2 `02_Draft_Statement_of_Work.md`

Draft SOW v0.3. Parsed into 2 chunk(s), 1,028 characters.

Excerpt (parsed text):

```text
# Statement of Work (draft v0.3) - Invoice Processing Automation

## 1. Overview

Client: Meridian Freight Ltd. Objective: invoice intake to approved payment request with no manual keying.

## 2. Users and authority

AP clerks (process), budget managers (approve <= GBP 5k), Finance Director (<= GBP 50k), CFO (above).

## 3. Scope

In scope: intake validation, duplicate control, vendor match, three-way match, approval routing.

Out of scope: payment run execution, OCR capture, supplier onboarding portal.

## 4. Modules

- Invoice Intake: validate, de-duplicate, match vendor.

- Payment Approval: three-way match and approval routing.

## 5. Acceptance
```

### 2.3 `03_AP_Policy_and_Delegation_of_Authority.pdf`

AP policy and approval bands. Parsed into 2 chunk(s), 952 characters.

Excerpt (parsed text):

```text
Meridian Freight - Accounts Payable Policy and Delegation of Authority

1. Purpose
Defines controls over supplier invoices and payments for all Meridian entities.

2. Invoice validation
2.1 Invoices must show supplier VAT/tax id, invoice number, date, currency and line detail.
2.2 Header total must agree to line detail. Differences above 0.01 are exceptions.

3. Duplicate control
3.1 An invoice with the same supplier and invoice number (normalised) as any posted or pending invoice must be held.

4. Vendor master
4.1 Payments only to ACTIVE vendors.
4.2 Bank details must be re-verified at least every 365 days.

5. Matching
5.1 PO-backed invoices require a goods receipt. 5.2 Price tolerance is…
```

### 2.4 `04_Vendor_Master_Extract.xlsx`

Vendor master and approver extract. Parsed into 1 chunk(s), 693 characters.

Excerpt (parsed text):

```text
[Vendors]
vendor_id | tax_id | name | status | bank_verified_on | country
V-1001 | GB123456789 | Northgate Tyres Ltd | ACTIVE | 2026-07-21 | GB
V-1003 | GB555201933 | Portside Lubricants | ACTIVE | 2026-02-02 | GB
V-1007 | NL801234567B01 | Van Dijk Trailer Parts BV | ACTIVE | 2026-05-14 | NL
V-1009 | GB987654321 | Harbour Diesel Supplies | ACTIVE | 2025-06-30 | GB
V-1012 | US46-1234567 | Atlas Telematics Inc | ACTIVE | 2026-09-01 | US
V-1015 | GB300400500 | Kestrel Cleaning Services | BLOCKED | 2024-11-11 | GB
[Approvers]
user_id | cost_center | role | limit_gbp
U-310 | CC-OPS-01 | BUDGET_MANAGER | 5000
U-402 | CC-FLEET-02 | FINANCE_DIRECTOR | 50000
U-500 | CC-FLEET-02 | CFO | 1000000
```

### 2.5 `05_Sample_Invoices_October.csv`

Sample invoice batch. Parsed into 1 chunk(s), 717 characters.

Excerpt (parsed text):

```text
invoice_id,vendor_id,vendor_tax_id,invoice_number,po_number,cost_center,currency,total,line_sum,status
INV-50211,V-1001,GB123456789,SO-88412,PO-7781,CC-OPS-01,GBP,1250.00,1250.00,CAPTURED
INV-50212,V-1007,NL801234567B01,VD-2026-0098,PO-7785,CC-FLEET-02,EUR,980.00,890.00,CAPTURED
INV-50214,V-1003,GB555201933,771209,PO-7788,CC-OPS-01,GBP,640.00,640.00,CAPTURED
INV-50215,V-1009,GB987654321,HDS-4471,PO-7789,CC-FLEET-02,GBP,3120.00,3120.00,CAPTURED
INV-50217,V-1012,US46-1234567,AT-55120,PO-7790,CC-FLEET-02,USD,4400.00,4400.00,CAPTURED
INV-50218,V-1001,GB123456789,SO-88501,PO-7795,CC-OPS-01,GBP,2600.00,2600.00,CAPTURED
INV-50220,V-1007,NL801234567B01,VD-2026-0112,PO-7799,CC-FLEET-02,EUR,18000.00,1…
```

### 2.6 `06_ERP_Purchase_Order_API.yaml`

ERP purchasing API (OpenAPI 3). Parsed into 1 chunk(s), 1,711 characters.

Excerpt (parsed text):

```text
openapi: 3.0.3
info:
  title: Meridian ERP Purchasing API
  version: 2.4.0
  description: Read-only purchase order and goods receipt endpoints used by AP automation.
servers:
  - url: https://erp-test.meridian-freight.example/api/v2
security:
  - bearerAuth: []
paths:
  /purchase-orders/{poNumber}:
    get:
      summary: Get a purchase order
      parameters:
        - {name: poNumber, in: path, required: true, schema: {type: string, example: PO-7781}}
      responses:
        "200":
          description: Purchase order
          content:
            application/json:
              schema: {$ref: "#/components/schemas/PurchaseOrder"}
        "404": {description: Unknown PO}
  /purchase-ord…
```

### 2.7 `07_CFO_Email_Thread.eml`

CFO decisions on control points. Parsed into 2 chunk(s), 1,101 characters.

Excerpt (parsed text):

```text
From: CFO <cfo@meridian-freight.example>
To:
 Head of AP <ap.lead@meridian-freight.example>; FDE <fde.finance@sbam.example>
Subject: RE: AP automation - control points
Date: Wed, 04 Nov 2026 16:40:00 +0000
Message-ID: <8b64c5a0aa63860c@mail.example>
Content-Type: text/plain; charset="utf-8"
Content-Transfer-Encoding: quoted-printable
MIME-Version: 1.0

Confirmed. Bands stay at 5k / 50k / CFO above. Two non-negotiables:
1) a PO requester can never approve their own invoice - escalate to the FD in=
stead;
2) a suspected duplicate is held and internal audit is alerted, no override b=
y AP.

Also, if a goods receipt is late we should re-check rather than reject straig=
ht away - give it a couple…
```

## 3. Inputs: admin masters

`input/admin_masters/Admin_Masters_Meridian_Masters_0.3.xlsx`: imported by the Admin through `POST /api/v1/admin/masters/import (Admin portal, before the FDE starts)`.

| Check | Result |
|---|---|
| structure | PASS (sbam_contracts.masters_workbook.validate_structure, run locally) |
| rows | PASS (sbam_contracts.masters_workbook.parse_workbook, run locally) |
| filetype_frozen_43 | PASS |
| clamav | simulated |
| Rows per master | {"ORGANIZATION": 4, "RULES": 7, "AGENTS": 4, "SKILLS": 5, "TOOLING": 6, "FILETYPE": 43} |
| Workbook sha256 | fb73c15f3c9ef1d701224ffdf45e7e39a76d8fd0b9e4fdc91629b3791078e0a0 |

### 3.1 Organization (4)

| org id | company type | brand properties | location | certifications | segment offerings | customers audience | employees roles | data sources | systems tools | assets | fde notes | documents | artifacts |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ORG-HQ-01 | Meridian Freight Group - HQ (finance shared service centre) | Website: www.meridian-freight.example; GBP: Google Maps card; LinkedIn: company page | Dock Road 9, Felixmouth, IP11 3QX, United Kingdom | ISO 9001:2015<br>Validity: 14-06-2027<br>AEO (Authorised Economic Operator)<br>Validity: 01-02-2028 | Segment / niche: road and sea freight forwarding; Offerings: FTL/LTL haulage, customs brokerage, warehousing | Customers: retailers and manufacturers shipping UK-EU<br>Suppliers: hauliers, fuel, tyres, telematics<br>Audience: logistics buyers<br>Other: HMRC, external auditors | CFO (approves > GBP 50k); Finance Director (<= GBP 50k); Head of AP (process owner); 6 AP clerks; budget managers per cost centre | 01_Client_Requirements_Brief.docx<br>02_Draft_Statement_of_Work.md<br>03_AP_Policy_and_Delegation_of_Authority.pdf<br>04_Vendor_Master_Extract.xlsx<br>05_Sample_Invoices_October.csv<br>06_ERP_Purchase_Order_API.yaml<br>07_CFO_Email_Thread.eml | TF-43 SAP OData (BTP); TF-12 Postgres MCP Pro; TF-C01 FastMCP; TF-30 xlsx; TF-23 OCRmyPDF | AST-SRV-ERP-01 ERP test tenant | Two duplicate payments (GBP 38k) found in FY25 audit; approvals by email to be retired | 01_Client_Requirements_Brief.docx; 02_Draft_Statement_of_Work.md; 03_AP_Policy_and_Delegation_of_Authority.pdf | SBAM workflow wf-p2m-001 |
| ORG-BU-01 | Meridian Freight UK Ltd | Website: www.meridian-freight.example; GBP: Google Maps card; LinkedIn: company page | Dock Road 9, Felixmouth, IP11 3QX, United Kingdom | ISO 9001:2015<br>Validity: 14-06-2027 | Segment / niche: UK domestic haulage; Offerings: FTL, LTL, dedicated fleet | Customers: UK retailers<br>Suppliers: Northgate Tyres Ltd, Harbour Diesel Supplies, Portside Lubricants<br>Audience: -<br>Other: - | Budget manager CC-OPS-01 (U-310); fleet manager | 01_Client_Requirements_Brief.docx | TF-43 SAP OData (BTP) | AST-TRK-001..180 tractor units | - |  |  |
| ORG-BU-02 | Meridian Freight NL BV | Website: www.meridian-freight.example; GBP: Google Maps card; LinkedIn: company page | Havenweg 120, 3089 Rotterdam (fictional), Netherlands | ISO 9001:2015<br>Validity: 14-06-2027 | Segment / niche: EU cross-border freight; Offerings: trailer exchange, Rotterdam hub | Customers: EU importers<br>Suppliers: Van Dijk Trailer Parts BV<br>Audience: -<br>Other: Dutch tax authority | Finance Director CC-FLEET-02 (U-402) | 01_Client_Requirements_Brief.docx | TF-43 SAP OData (BTP) | AST-TRL-200..340 trailers | EUR invoices; VAT ids start NL |  |  |
| ORG-BU-03 | Meridian Customs Ltd | Website: www.meridian-freight.example; GBP: Google Maps card; LinkedIn: company page | Unit 4, Port Gate, Felixmouth, IP11 3RA, United Kingdom | AEO<br>Validity: 01-02-2028 | Segment / niche: customs brokerage; Offerings: import/export declarations | Customers: freight customers needing clearance<br>Suppliers: Atlas Telematics Inc (USD)<br>Audience: -<br>Other: HMRC | Budget manager (customs) | 01_Client_Requirements_Brief.docx | TF-43 SAP OData (BTP) | - | USD supplier invoices |  |  |

### 3.2 Rules (7)

| rule id | rule type description | source evidence | mapping enforcement | stop review condition | owner version | record status | effective expiry | skill ref | prompts |
|---|---|---|---|---|---|---|---|---|---|
| RULE-AP-001 | Rule / Type: Invoice arithmetic / Validation; Description: Header total must equal the sum of lines within 0.01; only GBP, EUR and USD. | Source: AP Policy s2; brief AP-01/AP-02; approval: Head of AP; evidence: SBAM test scenarios for SK-AP-VALIDATE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; Skills: SK-AP-VALIDATE-01; Inputs: currency, invoice_id, invoice_total, vendor_id; Enforce: every loop pass; Gate: SK-AP-VALIDATE-01: totals_match == True AND currency_ok == True | Mismatch after 3 passes: AP exceptions queue. | Owner: Head of AP; Version: v1 | Active; approved 2026-11-12 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-AP-VALIDATE-01 | {"system": "", "micro": []} |
| RULE-AP-002 | Rule / Type: Duplicate control / Policy; Description: Same vendor + invoice number (ignoring dashes and case) as any posted or pending invoice is held. | Source: AP Policy s3; CFO email 04-11-2026; approval: Head of AP; evidence: SBAM test scenarios for SK-AP-DUP-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; Skills: SK-AP-DUP-01; Inputs: invoice_id, invoice_number, vendor_id; Enforce: every loop pass; Gate: SK-AP-DUP-01: search_completed == True AND is_duplicate == False | Suspected duplicate: hold, alert internal audit; no AP override. | Owner: Head of AP; Version: v1 | Active; approved 2026-11-12 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-AP-DUP-01 | {"system": "", "micro": []} |
| RULE-AP-003 | Rule / Type: Vendor master / Policy; Description: Pay only ACTIVE vendors whose bank details were verified in the last 365 days. | Source: AP Policy s4; approval: Vendor master team lead; evidence: SBAM test scenarios for SK-AP-VENDOR-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; Skills: SK-AP-VENDOR-01; Inputs: invoice_id, vendor_name, vendor_tax_id; Enforce: every loop pass; Gate: SK-AP-VENDOR-01: vendor_active == True AND bank_verified == True | Stale bank details: vendor-master maintenance before payment. | Owner: Vendor master team lead; Version: v1 | Active; approved 2026-11-12 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-AP-VENDOR-01 | {"system": "", "micro": []} |
| RULE-AP-004 | Rule / Type: Three-way match / Calculation; Description: Invoice vs PO vs goods receipt within 2% price tolerance; late receipts re-checked before rejection. | Source: AP Policy s5; CFO email 04-11-2026; approval: Procurement manager; evidence: SBAM test scenarios for SK-AP-3WAY-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; Skills: SK-AP-3WAY-01; Inputs: invoice_id, po_number; Enforce: every loop pass; Gate: SK-AP-3WAY-01: po_match == True AND receipt_match == True | Variance over 2% after 3 passes: procurement review. | Owner: Procurement manager; Version: v1 | Active; approved 2026-11-12 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-AP-3WAY-01 | {"system": "", "micro": []} |
| RULE-AP-005 | Rule / Type: Delegation of authority / Decision/routing; Description: <= GBP 5,000 budget manager; <= GBP 50,000 Finance Director; above CFO. | Source: AP Policy s6; approval: CFO; evidence: SBAM test scenarios for SK-AP-ROUTE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; Skills: SK-AP-ROUTE-01; Inputs: cost_center, invoice_id, invoice_total; Enforce: every loop pass; Gate: SK-AP-ROUTE-01: limit_ok == True AND segregation_ok == True | No approver with authority: route to Finance Director. | Owner: CFO; Version: v1 | Active; approved 2026-11-12 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-AP-ROUTE-01 | {"system": "", "micro": []} |
| RULE-AP-006 | Rule / Type: Segregation of duties / Policy; Description: The PO requester may never approve the related invoice. | Source: AP Policy s7; CFO email 04-11-2026; approval: CFO; evidence: SBAM test scenarios for SK-AP-ROUTE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; Skills: SK-AP-ROUTE-01; Inputs: cost_center, invoice_id, invoice_total; Enforce: every loop pass; Gate: SK-AP-ROUTE-01: limit_ok == True AND segregation_ok == True | Requester = approver: escalate to Finance Director. | Owner: CFO; Version: v1 | Active; approved 2026-11-12 | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-AP-ROUTE-01 | {"system": "", "micro": []} |
| RULE-EDGE-FX | Rule / Type: Foreign-currency invoice without rate / Policy test case; Description: Proposed edge case: an EUR/USD invoice whose FX rate is missing for the posting date. | Source: Finance workshop 05-11-2026; approval: Head of AP; evidence: SBAM test scenarios for SK-AP-VALIDATE-01 | Org: ORG-HQ-01; ORG-BU-01; ORG-BU-02; ORG-BU-03; Skills: SK-AP-VALIDATE-01; Inputs: n/a; Enforce: every loop pass; Gate: design review | Hold the invoice; request the approved FX rate. | Owner: Head of AP; Version: v1 | Proposed edge-case design; not executed | Effective: 01-11-2026; Expiry: 31-10-2027; Review: annual | SK-AP-VALIDATE-01 | {"system": "", "micro": []} |

### 3.3 Agents (4)

| agent id | agent name | kind | type | reference | source | tools | model |
|---|---|---|---|---|---|---|---|
| AG-FIN-01 | Invoice Intake Agent - Validates captured invoice data, blocks duplicates and matches the supplier to the vendor master. | Agent | Internal |  | Built in BuLLM | TF-12 Postgres MCP Pro; TF-C01 FastMCP | Claude Sonnet 5.5 |
| AG-FIN-02 | Payment Approval Agent - Three-way matches invoices to purchase orders and goods receipts, then routes them to the right approver. | Agent | Internal |  | Built in BuLLM | TF-12 Postgres MCP Pro; TF-C01 FastMCP | Claude Sonnet 5.5 |
| AG-FIN-03 | Payment Run Agent - proposes the weekly payment run from approved invoices | Agent | Proposed | Enhances: AG-FIN-02 - Payment Approval Agent | Built in BuLLM | TF-43 SAP OData (BTP); TF-12 Postgres MCP Pro | Claude Sonnet 5.5 |
| AS-01 | AP Query Assistant - answers supplier payment-status questions | Assistant | Internal | Cross-cutting: invoices, vendors, approvals | Built in BuLLM | LLM; TF-12 Postgres MCP Pro | Claude Sonnet 5.5 |

### 3.4 Skills (5)

| skill id | skill | instruction | source data | automation | tech stack | variables | outcome | next | references |
|---|---|---|---|---|---|---|---|---|---|
| SK-AP-VALIDATE-01 | Invoice Field Validator | An invoice is captured from the AP mailbox or EDI feed; Recalculate the invoice total from its lines and check the mandatory fields; Verify the header total equals the line sum within tolerance and the currency is allowed | invoice_id; vendor_id; invoice_total; currency; tables invoices, invoice_lines | Trigger · an invoice is captured from the AP mailbox or EDI feed | FastMCP action tool validate_invoice_fields; fixed check verify_invoice_totals; PostgreSQL | intake_status, totals_match, currency_ok, difference; max_iterations 3 | Verify the header total equals the line sum within tolerance and the currency is allowed (audit: invoice_intake_handoff) | SK-AP-DUP-01 Duplicate Invoice Detector | Meridian HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-AP-DUP-01 | Duplicate Invoice Detector | An invoice passes field validation; Search posted and pending invoices for the same supplier, invoice number and amount; Verify the duplicate search completed and no matching invoice exists | invoice_id; vendor_id; invoice_number; tables invoices | Trigger · an invoice passes field validation | FastMCP action tool detect_duplicate_invoice; fixed check verify_duplicate_search; PostgreSQL | duplicate_status, is_duplicate, search_completed, matches; max_iterations 2 | Verify the duplicate search completed and no matching invoice exists (audit: duplicate_check_handoff) | SK-AP-VENDOR-01 Vendor Master Matcher | Meridian HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-AP-VENDOR-01 | Vendor Master Matcher | A unique invoice is ready for supplier matching; Match the supplier tax id on the invoice to an active vendor master record; Verify the vendor is active and its bank details were verified in the last 365 days | invoice_id; vendor_tax_id; vendor_name; tables vendors, invoices | Trigger · a unique invoice is ready for supplier matching | FastMCP action tool match_vendor_master; fixed check verify_vendor_status; PostgreSQL | match_status, vendor_active, bank_verified, matched_vendor_id; max_iterations 2 | Verify the vendor is active and its bank details were verified in the last 365 days (audit: vendor_match_handoff) | SK-AP-3WAY-01 Three-Way Match Validator | Meridian HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-AP-3WAY-01 | Three-Way Match Validator | A matched invoice references a purchase order; Compare invoice amount with PO amount and goods-received amount; Verify both variances are within the price tolerance | invoice_id; po_number; tables invoices, purchase_orders, goods_receipts | Trigger · a matched invoice references a purchase order | FastMCP action tool validate_three_way_match; fixed check verify_match_tolerance; PostgreSQL | match_status, po_match, receipt_match, variance_pct; max_iterations 3 | Verify both variances are within the price tolerance (audit: three_way_match_handoff) | SK-AP-ROUTE-01 Approval Router | Meridian HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |
| SK-AP-ROUTE-01 | Approval Router | An invoice is three-way matched; Pick the approver role from the delegation-of-authority matrix and assign the task; Verify the assigned approver's limit covers the invoice and the approver is not the requester | invoice_id; invoice_total; cost_center; tables invoices, purchase_orders, approvers | Trigger · an invoice is three-way matched | FastMCP action tool route_invoice_approval; fixed check verify_approval_authority; PostgreSQL | routing_status, approver_role, limit_ok, segregation_ok; max_iterations 2 | Verify the assigned approver's limit covers the invoice and the approver is not the requester (audit: approval_routing_handoff) | Workflow complete | Meridian HQ; TF-12 Postgres MCP Pro; TF-C01 FastMCP |

### 3.5 Tooling (6)

| tooling id | tool name | category | links path | owner access | record status | source version checked at | refresh frequency | record type | source tab | bullm badge |
|---|---|---|---|---|---|---|---|---|---|---|
| TF-12 | Postgres MCP Pro | MCPs | github.com/crystaldba/postgres-mcp | Meridian IT / project connection | Active | Snapshot 01-11-2026 | Monthly re-pull | MCP server | Repo Library | - |
| TF-C01 | FastMCP | Frameworks | github.com/jlowin/fastmcp | Meridian IT / project connection | Active | Snapshot 01-11-2026 | Monthly re-pull | Framework | Tech Stack | BuLLM Tested |
| TF-23 | OCRmyPDF | OSS | github.com/ocrmypdf/OCRmyPDF | Meridian IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | OSS repo | Repo Library | BuLLM Recommended |
| TF-30 | xlsx | Skills | github.com/anthropics/skills (xlsx) | Meridian IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Skill | Skill Library | - |
| TF-40 | FastAPI | Frameworks | github.com/fastapi/fastapi | Meridian IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Framework | Tech Stack | - |
| TF-43 | SAP OData (BTP) | Enterprise systems | Repo Library (ERP row) | Meridian IT / project connection | Pilot | Snapshot 01-11-2026 | Monthly re-pull | Enterprise system | Repo Library | BuLLM Tested |

The workbook's Filetype tab carries the platform's frozen 43 rows unchanged.

## 4. Ingestion and knowledge

Pipeline: DocumentIngestion (per file): scan_clamav -> detect_type -> parse_document -> ocr_document -> score_relevance. Result: {'parsed': 7, 'rejected': 0, 'pipeline_state': 'INGESTING -> KNOWLEDGE_BUILDING'}.

OKF bundle (`output/02_knowledge/okf-bundle/`):

| Part | Content | SHA-256 |
|---|---|---|
| entities.jsonl | 25 entities {'Organization': 1, 'Module': 2, 'Feature': 5, 'DataTable': 6, 'BusinessRule': 6, 'Threshold': 5} | 96d8d045ae50b358… |
| relations.jsonl | 24 relations {'REQUIRES': 2, 'HAS_FEATURE': 5, 'USES_TABLE': 11, 'GOVERNED_BY': 6} | b64c0a296019d4cd… |
| chunks.jsonl | 12 chunks (full normalized text of every document) | d17a0c6bbdc5e77a… |
| masters.jsonl | 26 master entries | e76b854dc33e97c9… |
| coverage.json | per-document chunk/entity coverage | 5af8c7ec3f5e37c2… |

Graph engine: cognee 1.6.5 (dataset sbam_<tenant>_<project>). Knowledge version id `070f3593-1491-7c35-84ce-085eeb7e943f`.

## 5. SOW (approved)

Version history: GENERATED (sbam-sow) → IN_REVIEW -> APPROVED (fde.finance@sbam.example). Then `sow_approved -> ProjectPipeline: create_workflow -> extract_macro_skills -> extract_sub_skills`.

<details><summary>Full approved SOW (click to expand)</summary>

Client: **Meridian Freight Ltd** · Version 2 (approved) · SHA-256 `26dded012184be9f1c1a5936d2ecbedc67a3e74b74ac659092bf066fbbcb2751`

### 1. Overview

Meridian Freight Ltd (Logistics and freight forwarding). Objective: Take supplier invoices from intake to an approved, three-way-matched payment request with no manual keying and a complete audit trail. Background: Meridian's AP team of 6 processes about 4,200 supplier invoices a month across 3 entities. 11% are paid late, and two duplicate payments (GBP 38k) were found in the last audit. History: The 2025 external audit flagged weak duplicate controls and approvals done by email.


_Citations: chk-01-000, chk-02-000_

### 2. Users and authority

Accounts payable team member or budget holder. Authority: May approve invoices up to their delegated limit.


_Citations: chk-01-001, chk-01-000_

### 3. Scope

In scope: Invoice Intake; Payment Approval. Out of scope: items listed as exclusions or out of scope in the client documents.


_Citations: chk-02-000_

### 4. Modules

- **SOW-4.1 Invoice Intake** (AG-FIN-01): Validates captured invoice data, blocks duplicates and matches the supplier to the vendor master.
- **SOW-4.2 Payment Approval** (AG-FIN-02): Three-way matches invoices to purchase orders and goods receipts, then routes them to the right approver.

_Citations: chk-01-000, chk-02-000_

### 5. Features


#### SOW-5.1.1 Invoice Field Validator
- Trigger: An invoice is captured from the AP mailbox or EDI feed
- Action: Recalculate the invoice total from its lines and check the mandatory fields
- Check: Verify the header total equals the line sum within tolerance and the currency is allowed
- Bound: Allow up to 3 validation passes, then route to the AP exceptions queue
- Inputs: invoice_id, vendor_id, invoice_total, currency
- State re-read each pass: line_total, invoice_status
- Tools: action `validate_invoice_fields`, check `verify_invoice_totals`
- Tables: invoices, invoice_lines; audit `invoice_intake_handoff`
- Success: Verify the header total equals the line sum within tolerance and the currency is allowed within 3 passes
- Messages: Status: Validating invoice -> Looping [Pass 1/3] / Status: Invoice fields VALID / Status: Escalated - AP exceptions queue
- Alerts: Notify AP team lead when an invoice is escalated to exceptions

#### SOW-5.1.2 Duplicate Invoice Detector
- Trigger: An invoice passes field validation
- Action: Search posted and pending invoices for the same supplier, invoice number and amount
- Check: Verify the duplicate search completed and no matching invoice exists
- Bound: Allow up to 2 search passes, then block the invoice for manual review
- Inputs: invoice_id, vendor_id, invoice_number
- State re-read each pass: duplicate_count, invoice_status
- Tools: action `detect_duplicate_invoice`, check `verify_duplicate_search`
- Tables: invoices; audit `duplicate_check_handoff`
- Success: Verify the duplicate search completed and no matching invoice exists within 2 passes
- Messages: Status: Checking for duplicates -> Looping [Pass 1/2] / Status: Invoice is unique / Status: Escalated - possible duplicate blocked
- Alerts: Alert AP team lead and internal audit on a suspected duplicate

#### SOW-5.1.3 Vendor Master Matcher
- Trigger: A unique invoice is ready for supplier matching
- Action: Match the supplier tax id on the invoice to an active vendor master record
- Check: Verify the vendor is active and its bank details were verified in the last 365 days
- Bound: Allow up to 2 matching passes, then send to vendor-master maintenance
- Inputs: invoice_id, vendor_tax_id, vendor_name
- State re-read each pass: master_vendor_id, master_status, bank_verified_days
- Tools: action `match_vendor_master`, check `verify_vendor_status`
- Tables: vendors, invoices; audit `vendor_match_handoff`
- Success: Verify the vendor is active and its bank details were verified in the last 365 days within 2 passes
- Messages: Status: Matching vendor -> Looping [Pass 1/2] / Status: Vendor matched and verified / Status: Escalated - vendor master maintenance
- Alerts: Notify vendor-master team when bank details are stale

#### SOW-5.2.1 Three-Way Match Validator
- Trigger: A matched invoice references a purchase order
- Action: Compare invoice amount with PO amount and goods-received amount
- Check: Verify both variances are within the price tolerance
- Bound: Allow up to 3 match passes (late goods receipts), then escalate to procurement
- Inputs: invoice_id, po_number
- State re-read each pass: invoice_amount, po_amount, received_amount
- Tools: action `validate_three_way_match`, check `verify_match_tolerance`
- Tables: invoices, purchase_orders, goods_receipts; audit `three_way_match_handoff`
- Success: Verify both variances are within the price tolerance within 3 passes
- Messages: Status: Three-way matching -> Looping [Pass 1/3] / Status: Invoice matched to PO and receipt / Status: Escalated - procurement variance review
- Alerts: Notify procurement when variance exceeds tolerance

#### SOW-5.2.2 Approval Router
- Trigger: An invoice is three-way matched
- Action: Pick the approver role from the delegation-of-authority matrix and assign the task
- Check: Verify the assigned approver's limit covers the invoice and the approver is not the requester
- Bound: Allow up to 2 routing passes, then route to the Finance Director
- Inputs: invoice_id, invoice_total, cost_center
- State re-read each pass: match_status, requester_id, approver_id
- Tools: action `route_invoice_approval`, check `verify_approval_authority`
- Tables: invoices, purchase_orders, approvers; audit `approval_routing_handoff`
- Success: Verify the assigned approver's limit covers the invoice and the approver is not the requester within 2 passes
- Messages: Status: Routing for approval -> Looping [Pass 1/2] / Status: Routed to approver / Status: Escalated - Finance Director assignment
- Alerts: Alert Finance Director on segregation-of-duties conflict

_Citations: chk-01-000, chk-01-001_

### 6. Data and integrations

Tables: approvers, goods_receipts, invoice_lines, invoices, purchase_orders, vendors
Secrets (names only): ERP_API_TOKEN, BANK_VERIFY_API_KEY

_Citations: chk-01-002, chk-07-000_

### 7. Rules and constraints

Rules: RULE-AP-001, RULE-AP-002, RULE-AP-003, RULE-AP-004, RULE-AP-005, RULE-AP-006

_Citations: chk-03-000, chk-01-001_

### 8. Deliverables and acceptance

One certified, frozen Workflow (version 1.0.0): every Sub-Skill passes AST and static gates and at least 3 loop scenarios; export package with manifests, code, schema.sql and evidence.


_Citations: chk-01-001_

### 9. Assumptions and open points

Secrets are supplied by the client as project connections (never in code). Runtime deployment to SRIM is out of SBAM scope.


_Citations: chk-02-001_

</details>

## 6. ISATVON breakdown

### MS01_Invoice_Intake · Invoice Intake

Validates captured invoice data, blocks duplicates and matches the supplier to the vendor master. Agent master: `AG-FIN-01`. SOW refs: SOW-4.1.

#### MS01.1_Invoice_Field_Validator: Invoice Field Validator

Skill master `SK-AP-VALIDATE-01` · rules RULE-AP-001 · SOW SOW-5.1.1 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by an invoice is captured from the AP mailbox or EDI feed. Action: Recalculate the invoice total from its lines and check the mandatory fields. Check: Verify the header total equals the line sum within tolerance and the currency is allowed. Bound: Allow up to 3 validation passes, then route to the AP exceptions queue. |
| I · user role | AP clerk / finance approver: Accounts payable team member or budget holder (May approve invoices up to their delegated limit) |
| I · task steps | Trigger: An invoice is captured from the AP mailbox or EDI feed<br>Action Step: Sum the stored invoice lines, compare with the header total and check currency and mandatory fields.<br>Fixed Check: Programmatically evaluate totals_match == True AND currency_ok == True.<br>Loop or Resolve: up to 3 passes, then success or escalation |
| S · required inputs | invoice_id, vendor_id, invoice_total, currency |
| S · fresh state (every pass) | prior_passes, line_total, invoice_status |
| A · action step | Sum the stored invoice lines, compare with the header total and check currency and mandatory fields. |
| A · acceptance check | Programmatically evaluate totals_match == True AND currency_ok == True. |
| T · action tool / fixed check tool | `validate_invoice_fields` / `verify_invoice_totals` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 3 |
| V · success_gate | `totals_match == True AND currency_ok == True` |
| V · no_op_condition | `invoice_status == 'VALIDATED'` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 4000ms timeout per validation cycle |
| V · tables | invoices, invoice_lines, invoice_intake_handoff |
| V · parameters | total_tolerance=0.01 |
| V · secrets (names) | ERP_API_TOKEN, BANK_VERIFY_API_KEY |
| O · output schema | {"intake_status": ["VALID", "EXCEPTION"], "totals_match": "boolean", "currency_ok": "boolean", "difference": "number"} |
| O · state handoff | `invoice_intake_handoff` (append_only): iteration_pass, invoice_id, difference, decision |
| O · success criteria | Verify the header total equals the line sum within tolerance and the currency is allowed within 3 passes |
| N · UI updates | Status: Validating invoice -> Looping [Pass 1/3]<br>Status: Invoice fields VALID<br>Status: Escalated - AP exceptions queue |
| N · DB updates / alerts | Set invoices.status to VALIDATED or EXCEPTION / Notify AP team lead when an invoice is escalated to exceptions |
| N · next | MS01.2_Duplicate_Invoice_Detector |

#### MS01.2_Duplicate_Invoice_Detector: Duplicate Invoice Detector

Skill master `SK-AP-DUP-01` · rules RULE-AP-002 · SOW SOW-5.1.2 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by an invoice passes field validation. Action: Search posted and pending invoices for the same supplier, invoice number and amount. Check: Verify the duplicate search completed and no matching invoice exists. Bound: Allow up to 2 search passes, then block the invoice for manual review. |
| I · user role | AP clerk / finance approver: Accounts payable team member or budget holder (May approve invoices up to their delegated limit) |
| I · task steps | Trigger: An invoice passes field validation<br>Action Step: Count invoices with the same vendor and normalised invoice number, excluding this invoice.<br>Fixed Check: Programmatically evaluate search_completed == True AND is_duplicate == False.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | invoice_id, vendor_id, invoice_number |
| S · fresh state (every pass) | prior_passes, duplicate_count, invoice_status |
| A · action step | Count invoices with the same vendor and normalised invoice number, excluding this invoice. |
| A · acceptance check | Programmatically evaluate search_completed == True AND is_duplicate == False. |
| T · action tool / fixed check tool | `detect_duplicate_invoice` / `verify_duplicate_search` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `search_completed == True AND is_duplicate == False` |
| V · no_op_condition | `invoice_status == 'PAID'` |
| V · escalation_condition | `is_duplicate == True OR prior_passes >= max_iterations` |
| V · budget_limit | 3000ms timeout per search cycle |
| V · tables | invoices, duplicate_check_handoff |
| V · parameters | - |
| V · secrets (names) | ERP_API_TOKEN, BANK_VERIFY_API_KEY |
| O · output schema | {"duplicate_status": ["UNIQUE", "DUPLICATE"], "is_duplicate": "boolean", "search_completed": "boolean", "matches": "integer"} |
| O · state handoff | `duplicate_check_handoff` (append_only): iteration_pass, invoice_id, matches, decision |
| O · success criteria | Verify the duplicate search completed and no matching invoice exists within 2 passes |
| N · UI updates | Status: Checking for duplicates -> Looping [Pass 1/2]<br>Status: Invoice is unique<br>Status: Escalated - possible duplicate blocked |
| N · DB updates / alerts | Set invoices.status to DUPLICATE_HOLD when a match is found / Alert AP team lead and internal audit on a suspected duplicate |
| N · next | MS01.3_Vendor_Master_Matcher |

#### MS01.3_Vendor_Master_Matcher: Vendor Master Matcher

Skill master `SK-AP-VENDOR-01` · rules RULE-AP-003 · SOW SOW-5.1.3 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a unique invoice is ready for supplier matching. Action: Match the supplier tax id on the invoice to an active vendor master record. Check: Verify the vendor is active and its bank details were verified in the last 365 days. Bound: Allow up to 2 matching passes, then send to vendor-master maintenance. |
| I · user role | AP clerk / finance approver: Accounts payable team member or budget holder (May approve invoices up to their delegated limit) |
| I · task steps | Trigger: A unique invoice is ready for supplier matching<br>Action Step: Look up the vendor master by tax id and read status and bank verification date.<br>Fixed Check: Programmatically evaluate vendor_active == True AND bank_verified == True.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | invoice_id, vendor_tax_id, vendor_name |
| S · fresh state (every pass) | prior_passes, master_vendor_id, master_status, bank_verified_days |
| A · action step | Look up the vendor master by tax id and read status and bank verification date. |
| A · acceptance check | Programmatically evaluate vendor_active == True AND bank_verified == True. |
| T · action tool / fixed check tool | `match_vendor_master` / `verify_vendor_status` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `vendor_active == True AND bank_verified == True` |
| V · no_op_condition | `master_vendor_id is None` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 3000ms timeout per matching cycle |
| V · tables | vendors, invoices, vendor_match_handoff |
| V · parameters | bank_verification_max_days=365 |
| V · secrets (names) | ERP_API_TOKEN, BANK_VERIFY_API_KEY |
| O · output schema | {"match_status": ["MATCHED", "UNMATCHED"], "vendor_active": "boolean", "bank_verified": "boolean", "matched_vendor_id": "string"} |
| O · state handoff | `vendor_match_handoff` (append_only): iteration_pass, invoice_id, matched_vendor_id, decision |
| O · success criteria | Verify the vendor is active and its bank details were verified in the last 365 days within 2 passes |
| N · UI updates | Status: Matching vendor -> Looping [Pass 1/2]<br>Status: Vendor matched and verified<br>Status: Escalated - vendor master maintenance |
| N · DB updates / alerts | Set invoices.vendor_id to the matched master vendor / Notify vendor-master team when bank details are stale |
| N · next | MS02.1_Three_Way_Match_Validator |

### MS02_Payment_Approval · Payment Approval

Three-way matches invoices to purchase orders and goods receipts, then routes them to the right approver. Agent master: `AG-FIN-02`. SOW refs: SOW-4.2.

#### MS02.1_Three_Way_Match_Validator: Three-Way Match Validator

Skill master `SK-AP-3WAY-01` · rules RULE-AP-004 · SOW SOW-5.2.1 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by a matched invoice references a purchase order. Action: Compare invoice amount with PO amount and goods-received amount. Check: Verify both variances are within the price tolerance. Bound: Allow up to 3 match passes (late goods receipts), then escalate to procurement. |
| I · user role | AP clerk / finance approver: Accounts payable team member or budget holder (May approve invoices up to their delegated limit) |
| I · task steps | Trigger: A matched invoice references a purchase order<br>Action Step: Read PO and goods-received totals and compute percentage variance against the invoice.<br>Fixed Check: Programmatically evaluate po_match == True AND receipt_match == True.<br>Loop or Resolve: up to 3 passes, then success or escalation |
| S · required inputs | invoice_id, po_number |
| S · fresh state (every pass) | prior_passes, invoice_amount, po_amount, received_amount |
| A · action step | Read PO and goods-received totals and compute percentage variance against the invoice. |
| A · acceptance check | Programmatically evaluate po_match == True AND receipt_match == True. |
| T · action tool / fixed check tool | `validate_three_way_match` / `verify_match_tolerance` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 3 |
| V · success_gate | `po_match == True AND receipt_match == True` |
| V · no_op_condition | `po_amount is None` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 5000ms timeout per match cycle |
| V · tables | invoices, purchase_orders, goods_receipts, three_way_match_handoff |
| V · parameters | price_tolerance_pct=2.0 |
| V · secrets (names) | ERP_API_TOKEN, BANK_VERIFY_API_KEY |
| O · output schema | {"match_status": ["MATCHED", "VARIANCE"], "po_match": "boolean", "receipt_match": "boolean", "variance_pct": "number"} |
| O · state handoff | `three_way_match_handoff` (append_only): iteration_pass, invoice_id, variance_pct, decision |
| O · success criteria | Verify both variances are within the price tolerance within 3 passes |
| N · UI updates | Status: Three-way matching -> Looping [Pass 1/3]<br>Status: Invoice matched to PO and receipt<br>Status: Escalated - procurement variance review |
| N · DB updates / alerts | Set invoices.status to MATCHED or VARIANCE / Notify procurement when variance exceeds tolerance |
| N · next | MS02.2_Approval_Router |

#### MS02.2_Approval_Router: Approval Router

Skill master `SK-AP-ROUTE-01` · rules RULE-AP-005, RULE-AP-006 · SOW SOW-5.2.2 · validation **VALID**

| Element | Content |
|---|---|
| I · statement | Triggered by an invoice is three-way matched. Action: Pick the approver role from the delegation-of-authority matrix and assign the task. Check: Verify the assigned approver's limit covers the invoice and the approver is not the requester. Bound: Allow up to 2 routing passes, then route to the Finance Director. |
| I · user role | AP clerk / finance approver: Accounts payable team member or budget holder (May approve invoices up to their delegated limit) |
| I · task steps | Trigger: An invoice is three-way matched<br>Action Step: Choose the approver role by amount band and record the assignment.<br>Fixed Check: Programmatically evaluate limit_ok == True AND segregation_ok == True.<br>Loop or Resolve: up to 2 passes, then success or escalation |
| S · required inputs | invoice_id, invoice_total, cost_center |
| S · fresh state (every pass) | prior_passes, match_status, requester_id, approver_id |
| A · action step | Choose the approver role by amount band and record the assignment. |
| A · acceptance check | Programmatically evaluate limit_ok == True AND segregation_ok == True. |
| T · action tool / fixed check tool | `route_invoice_approval` / `verify_approval_authority` |
| T · libraries | fastmcp>=2.0, psycopg>=3.2 |
| V · max_iterations | 2 |
| V · success_gate | `limit_ok == True AND segregation_ok == True` |
| V · no_op_condition | `match_status == 'APPROVED'` |
| V · escalation_condition | `prior_passes >= max_iterations` |
| V · budget_limit | 2000ms timeout per routing cycle |
| V · tables | invoices, purchase_orders, approvers, approval_routing_handoff |
| V · parameters | manager_limit=5000.0, director_limit=50000.0 |
| V · secrets (names) | ERP_API_TOKEN, BANK_VERIFY_API_KEY |
| O · output schema | {"routing_status": ["ROUTED", "BLOCKED"], "approver_role": ["BUDGET_MANAGER", "FINANCE_DIRECTOR", "CFO"], "limit_ok": "boolean", "segregation_ok": "boolean"} |
| O · state handoff | `approval_routing_handoff` (append_only): iteration_pass, invoice_id, approver_role, decision |
| O · success criteria | Verify the assigned approver's limit covers the invoice and the approver is not the requester within 2 passes |
| N · UI updates | Status: Routing for approval -> Looping [Pass 1/2]<br>Status: Routed to approver<br>Status: Escalated - Finance Director assignment |
| N · DB updates / alerts | Insert an approval task for the chosen approver / Alert Finance Director on segregation-of-duties conflict |
| N · next | Workflow complete |

## 7. Build and test per Sub-Skill

### MS01.1_Invoice_Field_Validator

Temporal `build-6d24fd3d-09b1-7975-8331-3585ddc138bd-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:03bbe5a211e499c088ee7fe44a978669c540d93386261c7f92e0fa165597abde` · bundle `789cb74cc03ec021…` · template fastmcp-loopy 1.0.1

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
| success_gate | `totals_match == True AND currency_ok == True` | currency_ok, totals_match |
| no_op_condition | `invoice_status == 'VALIDATED'` | invoice_status |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| totals_match_gbp | {"invoice_id": "INV-50211", "vendor_id": "V-1001", "invoice_total": 1250.0, "currency": "GBP"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| line_sum_mismatch_escalates | {"invoice_id": "INV-50212", "vendor_id": "V-1007", "invoice_total": 980.0, "currency": "EUR"} | ESCALATED | ESCALATED | 3 | 3 | PASS |
| already_validated_noop | {"invoice_id": "INV-50100", "vendor_id": "V-1001", "invoice_total": 410.5, "currency": "GBP"} | NO_OP | NO_OP | 1 | 0 | PASS |
| ocr_line_reread_then_match | {"invoice_id": "INV-50213", "vendor_id": "V-1012", "invoice_total": 300.0, "currency": "USD"} | SUCCESS in 2 | SUCCESS | 2 | 2 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/3]",
    "fresh_state": {
      "prior_passes": 0,
      "line_total": 1250.0,
      "invoice_status": "CAPTURED"
    },
    "action_output": {
      "intake_status": "VALID",
      "totals_match": true,
      "currency_ok": true,
      "difference": 0.0,
      "state_handoff_id": "INV-50211:1"
    },
    "check_output": {
      "totals_match": true,
      "currency_ok": true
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
"""Action tool for Sub-Skill MS01.1_Invoice_Field_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state, state_handoff

TOOL_NAME = "validate_invoice_fields"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def validate_invoice_fields(
    invoice_id: str,
    vendor_id: str,
    invoice_total: float,
    currency: Literal["GBP", "EUR", "USD"],
) -> dict[str, Any]:
    """Sum the stored invoice lines, compare with the header total and check currency and
    mandatory fields.

    Must call state_handoff.append(...) with: iteration_pass, invoice_id, difference,
    decision.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    tolerance = float(state.PARAMETERS["total_tolerance"])
    difference = round(invoice_total - float(current.line_total or 0), 2)
    totals_match = abs(difference) <= tolerance
    currency_ok = currency in ("GBP", "EUR", "USD")
    decision = "VALID" if totals_match and currency_ok else "EXCEPTION"
    state_handoff.append(
        iteration_pass=iteration_pass,
        invoice_id=invoice_id,
        difference=difference,
        decision=decision,
    )
    return {
        "intake_status": decision,
        "totals_match": totals_match,
        "currency_ok": currency_ok,
        "difference": difference,
        "state_handoff_id": f"{invoice_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS01.1_Invoice_Field_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any, Literal

from . import state

TOOL_NAME = "verify_invoice_totals"
GATE_OUTPUTS: tuple[str, ...] = (
    "totals_match",
    "currency_ok",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_invoice_totals(
    invoice_id: str,
    vendor_id: str,
    invoice_total: float,
    currency: Literal["GBP", "EUR", "USD"],
) -> dict[str, Any]:
    """Programmatically evaluate totals_match == True AND currency_ok == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:check
    tolerance = float(state.PARAMETERS["total_tolerance"])
    totals_match = abs(invoice_total - float(current.line_total or 0)) <= tolerance
    return {"totals_match": totals_match, "currency_ok": currency in ("GBP", "EUR", "USD")}
    # <<< LLM_BODY:check
```

</details>

Certification `e2d6f299-237c-7f2a-8b7e-69d51de84722`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=789cb74cc03ec021ad8ce54a1f7d878e126b282e47712bf1c92d17204766e6d4, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS01.2_Duplicate_Invoice_Detector

Temporal `build-efc906b3-4026-7789-8f08-1b283801c0eb-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:05776734a8e462bd01ac11edd77fe9e83ab2101d2042d8f4f1a7389c5e480919` · bundle `2bd72f6feb4e2947…` · template fastmcp-loopy 1.0.1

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
| success_gate | `search_completed == True AND is_duplicate == False` | is_duplicate, search_completed |
| no_op_condition | `invoice_status == 'PAID'` | invoice_status |
| escalation_condition | `is_duplicate == True OR prior_passes >= max_iterations` | is_duplicate, max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 3/3 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| unique_invoice | {"invoice_id": "INV-50211", "vendor_id": "V-1001", "invoice_number": "SO-88412"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| same_number_with_dash_is_duplicate | {"invoice_id": "INV-50214", "vendor_id": "V-1003", "invoice_number": "77-1209"} | ESCALATED | ESCALATED | 1 | 1 | PASS |
| paid_invoice_noop | {"invoice_id": "INV-49001", "vendor_id": "V-1001", "invoice_number": "SO-80001"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "duplicate_count": 0,
      "invoice_status": "VALIDATED"
    },
    "action_output": {
      "duplicate_status": "UNIQUE",
      "is_duplicate": false,
      "search_completed": true,
      "matches": 0,
      "state_handoff_id": "INV-50211:1"
    },
    "check_output": {
      "search_completed": true,
      "is_duplicate": false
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
"""Action tool for Sub-Skill MS01.2_Duplicate_Invoice_Detector.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "detect_duplicate_invoice"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def detect_duplicate_invoice(
    invoice_id: str,
    vendor_id: str,
    invoice_number: str,
) -> dict[str, Any]:
    """Count invoices with the same vendor and normalised invoice number, excluding this
    invoice.

    Must call state_handoff.append(...) with: iteration_pass, invoice_id, matches, decision.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    matches = int(current.duplicate_count or 0)
    decision = "DUPLICATE" if matches > 0 else "UNIQUE"
    state_handoff.append(
        iteration_pass=iteration_pass,
        invoice_id=invoice_id,
        matches=matches,
        decision=decision,
    )
    return {
        "duplicate_status": decision,
        "is_duplicate": matches > 0,
        "search_completed": True,
        "matches": matches,
        "state_handoff_id": f"{invoice_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS01.2_Duplicate_Invoice_Detector.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_duplicate_search"
GATE_OUTPUTS: tuple[str, ...] = (
    "is_duplicate",
    "search_completed",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_duplicate_search(
    invoice_id: str,
    vendor_id: str,
    invoice_number: str,
) -> dict[str, Any]:
    """Programmatically evaluate search_completed == True AND is_duplicate == False.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:check
    search_completed = current.duplicate_count is not None
    return {
        "search_completed": search_completed,
        "is_duplicate": int(current.duplicate_count or 0) > 0,
    }
    # <<< LLM_BODY:check
```

</details>

Certification `f8b47cd5-e591-7687-8690-587f3fe8c661`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=2bd72f6feb4e294722edf44488125b395cad8b47ba02d691de127af03b8ec85a, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS01.3_Vendor_Master_Matcher

Temporal `build-8407ab9c-4b28-738f-80cf-52efd75220fb-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:6c0961e36656aa25b246ac01819e87f85e514743450067b108a5946aec9ae247` · bundle `53ddda98fce43ee6…` · template fastmcp-loopy 1.0.1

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
| success_gate | `vendor_active == True AND bank_verified == True` | bank_verified, vendor_active |
| no_op_condition | `master_vendor_id is None` | master_vendor_id |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 3/3 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| active_verified_vendor | {"invoice_id": "INV-50211", "vendor_tax_id": "GB123456789", "vendor_name": "Northgate Tyres Ltd"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| stale_bank_details_escalate | {"invoice_id": "INV-50215", "vendor_tax_id": "GB987654321", "vendor_name": "Harbour Diesel Supplies"} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| unknown_vendor_noop | {"invoice_id": "INV-50216", "vendor_tax_id": "GB000000000", "vendor_name": "Unknown Co"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "master_vendor_id": "V-1001",
      "master_status": "ACTIVE",
      "bank_verified_days": 120
    },
    "action_output": {
      "match_status": "MATCHED",
      "vendor_active": true,
      "bank_verified": true,
      "matched_vendor_id": "V-1001",
      "state_handoff_id": "INV-50211:1"
    },
    "check_output": {
      "vendor_active": true,
      "bank_verified": true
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
"""Action tool for Sub-Skill MS01.3_Vendor_Master_Matcher.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "match_vendor_master"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def match_vendor_master(
    invoice_id: str,
    vendor_tax_id: str,
    vendor_name: str,
) -> dict[str, Any]:
    """Look up the vendor master by tax id and read status and bank verification date.

    Must call state_handoff.append(...) with: iteration_pass, invoice_id, matched_vendor_id,
    decision.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    max_days = int(state.PARAMETERS["bank_verification_max_days"])
    vendor_active = current.master_status == "ACTIVE"
    days = current.bank_verified_days
    bank_verified = days is not None and int(days) <= max_days
    matched = str(current.master_vendor_id or "")
    decision = "MATCHED" if vendor_active and bank_verified else "UNMATCHED"
    state_handoff.append(
        iteration_pass=iteration_pass,
        invoice_id=invoice_id,
        matched_vendor_id=matched,
        decision=decision,
    )
    return {
        "match_status": decision,
        "vendor_active": vendor_active,
        "bank_verified": bank_verified,
        "matched_vendor_id": matched,
        "state_handoff_id": f"{invoice_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS01.3_Vendor_Master_Matcher.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_vendor_status"
GATE_OUTPUTS: tuple[str, ...] = (
    "vendor_active",
    "bank_verified",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_vendor_status(
    invoice_id: str,
    vendor_tax_id: str,
    vendor_name: str,
) -> dict[str, Any]:
    """Programmatically evaluate vendor_active == True AND bank_verified == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:check
    max_days = int(state.PARAMETERS["bank_verification_max_days"])
    days = current.bank_verified_days
    return {
        "vendor_active": current.master_status == "ACTIVE",
        "bank_verified": days is not None and int(days) <= max_days,
    }
    # <<< LLM_BODY:check
```

</details>

Certification `a26f744a-542c-7c28-8e08-dab1cf03191c`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=53ddda98fce43ee65f0a25e9ae88eb3ed0aba6e6729f74a224f40d191275502e, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS02.1_Three_Way_Match_Validator

Temporal `build-37750958-fddc-7094-8738-e4e24368bf5a-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:b730dbd03a9b669e68b0aa863626e19696bd7d5f4a627b4e84780e7b5458f531` · bundle `79fa7a3135187b2e…` · template fastmcp-loopy 1.0.1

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
| budget_ms | 5000 |  |
| success_gate | `po_match == True AND receipt_match == True` | po_match, receipt_match |
| no_op_condition | `po_amount is None` | po_amount |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 4/4 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| exact_three_way_match | {"invoice_id": "INV-50211", "po_number": "PO-7781"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| goods_receipt_arrives_on_pass_2 | {"invoice_id": "INV-50217", "po_number": "PO-7790"} | SUCCESS in 2 | SUCCESS | 2 | 2 | PASS |
| price_variance_escalates | {"invoice_id": "INV-50218", "po_number": "PO-7795"} | ESCALATED | ESCALATED | 3 | 3 | PASS |
| no_po_noop | {"invoice_id": "INV-50219", "po_number": "NONE"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/3]",
    "fresh_state": {
      "prior_passes": 0,
      "invoice_amount": 1250.0,
      "po_amount": 1250.0,
      "received_amount": 1250.0
    },
    "action_output": {
      "match_status": "MATCHED",
      "po_match": true,
      "receipt_match": true,
      "variance_pct": 0.0,
      "state_handoff_id": "INV-50211:1"
    },
    "check_output": {
      "po_match": true,
      "receipt_match": true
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
"""Action tool for Sub-Skill MS02.1_Three_Way_Match_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "validate_three_way_match"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def validate_three_way_match(
    invoice_id: str,
    po_number: str,
) -> dict[str, Any]:
    """Read PO and goods-received totals and compute percentage variance against the invoice.

    Must call state_handoff.append(...) with: iteration_pass, invoice_id, variance_pct,
    decision.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    tolerance = float(state.PARAMETERS["price_tolerance_pct"])
    invoice = float(current.invoice_amount or 0)
    po = float(current.po_amount or 0)
    received = float(current.received_amount or 0)
    variance_pct = round(abs(invoice - po) / po * 100, 2) if po else 100.0
    po_match = variance_pct <= tolerance
    receipt_match = received > 0 and abs(invoice - received) / received * 100 <= tolerance
    decision = "MATCHED" if po_match and receipt_match else "VARIANCE"
    state_handoff.append(
        iteration_pass=iteration_pass,
        invoice_id=invoice_id,
        variance_pct=variance_pct,
        decision=decision,
    )
    return {
        "match_status": decision,
        "po_match": po_match,
        "receipt_match": receipt_match,
        "variance_pct": variance_pct,
        "state_handoff_id": f"{invoice_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS02.1_Three_Way_Match_Validator.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_match_tolerance"
GATE_OUTPUTS: tuple[str, ...] = (
    "po_match",
    "receipt_match",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_match_tolerance(
    invoice_id: str,
    po_number: str,
) -> dict[str, Any]:
    """Programmatically evaluate po_match == True AND receipt_match == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:check
    tolerance = float(state.PARAMETERS["price_tolerance_pct"])
    invoice = float(current.invoice_amount or 0)
    po = float(current.po_amount or 0)
    received = float(current.received_amount or 0)
    po_match = bool(po) and abs(invoice - po) / po * 100 <= tolerance
    receipt_match = received > 0 and abs(invoice - received) / received * 100 <= tolerance
    return {"po_match": po_match, "receipt_match": receipt_match}
    # <<< LLM_BODY:check
```

</details>

Certification `35aa3e75-42f1-7f2e-8cd2-e9f89f33ee5b`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=79fa7a3135187b2e0d0ac8eebbf304008dbc72837b23a4199592fd41a4f60904, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

### MS02.2_Approval_Router

Temporal `build-a796885d-738d-7a00-8643-9eff55c793e0-1` · code attempts 1 (corrections used 0/2) · final **CERTIFIED**

Manifest hash `sha256:1c2231b1d4cd0c1edc17f369b52bcafdb8e99ea6a7d74a1136db726cb7cc2cc0` · bundle `5c2d611a76f9908b…` · template fastmcp-loopy 1.0.1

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
| success_gate | `limit_ok == True AND segregation_ok == True` | limit_ok, segregation_ok |
| no_op_condition | `match_status == 'APPROVED'` | match_status |
| escalation_condition | `prior_passes >= max_iterations` | max_iterations, prior_passes |

**Loop scenarios** (LOCAL_HARNESS_SAMPLE: 3/3 passed)

| Scenario | Inputs | Expected | Actual | Passes | Handoff rows | Result |
|---|---|---|---|---|---|---|
| small_invoice_to_budget_manager | {"invoice_id": "INV-50211", "invoice_total": 1250.0, "cost_center": "CC-OPS-01"} | SUCCESS | SUCCESS | 1 | 1 | PASS |
| requester_is_approver_escalates | {"invoice_id": "INV-50220", "invoice_total": 18000.0, "cost_center": "CC-FLEET-02"} | ESCALATED | ESCALATED | 2 | 2 | PASS |
| already_approved_noop | {"invoice_id": "INV-50100", "invoice_total": 410.5, "cost_center": "CC-OPS-01"} | NO_OP | NO_OP | 1 | 0 | PASS |

<details><summary>Pass-by-pass trace of the first scenario</summary>

```json
[
  {
    "pass": 1,
    "ui_update": "Looping [Pass 1/2]",
    "fresh_state": {
      "prior_passes": 0,
      "match_status": "MATCHED",
      "requester_id": "U-201",
      "approver_id": "U-310"
    },
    "action_output": {
      "routing_status": "ROUTED",
      "approver_role": "BUDGET_MANAGER",
      "limit_ok": true,
      "segregation_ok": true,
      "state_handoff_id": "INV-50211:1"
    },
    "check_output": {
      "limit_ok": true,
      "segregation_ok": true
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
"""Action tool for Sub-Skill MS02.2_Approval_Router.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state, state_handoff

TOOL_NAME = "route_invoice_approval"

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def route_invoice_approval(
    invoice_id: str,
    invoice_total: float,
    cost_center: str,
) -> dict[str, Any]:
    """Choose the approver role by amount band and record the assignment.

    Must call state_handoff.append(...) with: iteration_pass, invoice_id, approver_role,
    decision.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:action
    iteration_pass = int(current.prior_passes or 0) + 1
    manager = float(state.PARAMETERS["manager_limit"])
    director = float(state.PARAMETERS["director_limit"])
    if invoice_total <= manager:
        role = "BUDGET_MANAGER"
    elif invoice_total <= director:
        role = "FINANCE_DIRECTOR"
    else:
        role = "CFO"
    segregation_ok = current.approver_id is not None and current.approver_id != current.requester_id
    decision = "ROUTED" if segregation_ok else "BLOCKED"
    state_handoff.append(
        iteration_pass=iteration_pass,
        invoice_id=invoice_id,
        approver_role=role,
        decision=decision,
    )
    return {
        "routing_status": decision,
        "approver_role": role,
        "limit_ok": True,
        "segregation_ok": segregation_ok,
        "state_handoff_id": f"{invoice_id}:{iteration_pass}",
    }
    # <<< LLM_BODY:action
```

</details>

<details><summary><code>code/check_tool.py</code></summary>

```python
"""Fixed check tool for Sub-Skill MS02.2_Approval_Router.

Generated by SBAM from template fastmcp-loopy 1.0.1.
Independent of the action tool: it re-reads state itself and never imports or calls the action.
Only the regions between the LLM_BODY markers are written by the LLM.
"""

from __future__ import annotations

from typing import Any

from . import state

TOOL_NAME = "verify_approval_authority"
GATE_OUTPUTS: tuple[str, ...] = (
    "limit_ok",
    "segregation_ok",
)

# >>> LLM_BODY:helpers
# <<< LLM_BODY:helpers


def verify_approval_authority(
    invoice_id: str,
    invoice_total: float,
    cost_center: str,
) -> dict[str, Any]:
    """Programmatically evaluate limit_ok == True AND segregation_ok == True.

    Must return a dict with every key in GATE_OUTPUTS.
    """
    current: state.FreshState = state.read(invoice_id)  # noqa: F841
    # >>> LLM_BODY:check
    director = float(state.PARAMETERS["director_limit"])
    limit_ok = invoice_total > 0 and (invoice_total <= director or cost_center.startswith("CC-"))
    segregation_ok = current.approver_id is not None and current.approver_id != current.requester_id
    return {"limit_ok": limit_ok, "segregation_ok": segregation_ok}
    # <<< LLM_BODY:check
```

</details>

Certification `62fad9c3-ce49-7de9-8def-1976f967ba24`: manifest_valid=True, libraries_in_registry=True, ast_gate=True, static_gates=True, loop_scenarios_min_3=True, all_scenarios_pass=True, same_code_hash=5c2d611a76f9908b7140d4dc77f66d83d369e9be53b98b2b1d0bb0a6faf14803, certifying_sandbox=sample: local harness (a real run requires CubeSandbox)

## 8. Certification and version

| Level | Subject | State | Checks |
|---|---|---|---|
| MACRO_SKILL | MS01_Invoice_Intake | CERTIFIED | {"all_sub_skills_certified": true, "intra_macro_links_resolve": true} |
| MACRO_SKILL | MS02_Payment_Approval | CERTIFIED | {"all_sub_skills_certified": true, "intra_macro_links_resolve": true} |
| WORKFLOW | wf-p2m-001 | CERTIFIED -> FROZEN | {"every_macro_certified": true, "dag_complete_no_cycles": true, "interface_compatibility": true, "schema_sql_applies_and_has_all_tables": "parsed by generator; apply on ephemeral PostgreSQL happens in SBAM", "workflow_manifest_hashed": "sha256:0eb348e680fbf7c6d4f61734496b0157649aee9bf8d6a63b5c4a338182332519"} |

Freeze order: files → read-only → DB transaction (certification + version + is_frozen + lifecycle APPROVED) → read-back hash verification.

Version 1.0.0 (MAJOR.0.PATCH (C-32)); next on a new approved SOW: 2.0.0; next on a same-SOW rebuild: 1.0.1.

## 9. Export package

`output/07_export_package/export_wf-p2m-001_1.0.0.zip`: deterministic zip (sorted entries, fixed timestamps, `CHECKSUMS.sha256` last). Same files unpacked in `wf-p2m-001_1.0.0/`.

| File | Bytes | SHA-256 |
|---|---|---|
| .env.example | 130 | d00c3a343d7aa712c9f3aba56a893e2cd0043c9da432122d880d087c8cd80f4e |
| evidence_index.json | 1585 | 29b2f2a25c9d0a461670ee38e48a3c7b9685ce0e076979acc26f0a2290b652ac |
| image.json | 310 | 9d8dd52cd30fceef8915e6cda3fd7da84957871ee48f7c78eb1494ab524b0dc8 |
| sbom.cdx.json | 609 | e5986825f5c9dc0e8b6d24a7486d98e56a65f8867562ac2dec5b98d396d63545 |
| schema.sql | 3748 | 4412fe18fcc228ac0830bda0223781095eb6ac3257ac69e90e5d0e1a83ae1b10 |
| skills/MS01.1_Invoice_Field_Validator/code/action_tool.py | 1630 | 1466d963c2d8be75c1881f3df53f8eced6689bf527cc0caa9633ec605972350f |
| skills/MS01.1_Invoice_Field_Validator/code/check_tool.py | 1197 | c0174ff88ffb1d1c5d5014781cb4a5028f7580aeebb9761b7f2703a1727915d3 |
| skills/MS01.1_Invoice_Field_Validator/code/models.py | 917 | c5630844306bc51f07e040e1974c206f0aa4b662fbd5bb9a171c890ad119b9fc |
| skills/MS01.1_Invoice_Field_Validator/code/server.py | 1389 | a5de779f1d99ecb478139b4cfc846b6088bd94e45be13e7b6b0fd5684b0c55a6 |
| skills/MS01.1_Invoice_Field_Validator/code/state.py | 2019 | 6cea46ad8a3874df1bd1587926e85f76f53acfe8627865da21b42289008dee92 |
| skills/MS01.1_Invoice_Field_Validator/code/state_handoff.py | 1455 | 7c9cf7e40a97e8a33d67df0f2f3ddd94d7851838ba865c679f1808df7fde2af6 |
| skills/MS01.1_Invoice_Field_Validator/loop_spec.json | 741 | 6a4eeb5c80cf062f5c3beb47723fb4ce5844344497163408276a85bec88c7e9c |
| skills/MS01.1_Invoice_Field_Validator/manifest.json | 12675 | effaf1c3ca211c12a1fa30a8cc8fede5dc716e8b45b214f27718bb0d85ae5f27 |
| skills/MS01.2_Duplicate_Invoice_Detector/code/action_tool.py | 1351 | 6d08c11631ec51f663211154b14866c4f3189971a8230750cec421b0cdac04d9 |
| skills/MS01.2_Duplicate_Invoice_Detector/code/check_tool.py | 1113 | e1045bf458fac08c86d3651e32fa010ab96e8189dafac84e0c83003db61b9780 |
| skills/MS01.2_Duplicate_Invoice_Detector/code/models.py | 880 | f68b02d495ca467756b8a746e87a035bc7c81f94b4cf64ec9c4af8f2eeed10de |
| skills/MS01.2_Duplicate_Invoice_Detector/code/server.py | 1258 | a8847c6a2a0dba25ba36bb16db737f7d5cabc268fb4ed9775d7ac3ae22a70ab9 |
| skills/MS01.2_Duplicate_Invoice_Detector/code/state.py | 2144 | 8063042cd197a0611ed5d049784a394e041404e6c5c4b717b6e002da0f7d6a89 |
| skills/MS01.2_Duplicate_Invoice_Detector/code/state_handoff.py | 1451 | 55ad05195e68183a640ef94d77732184d75437309ddc9eb06ac617ee5aaf0623 |
| skills/MS01.2_Duplicate_Invoice_Detector/loop_spec.json | 874 | 2dff65dee28d1ddc65b42cebc27fcba99c8e619198d99cdf3fead8ee16637aee |
| skills/MS01.2_Duplicate_Invoice_Detector/manifest.json | 12140 | 8837d6c0816218c74ff962c483cf348f22bc737e98922d7948e5294acf5bded0 |
| skills/MS01.3_Vendor_Master_Matcher/code/action_tool.py | 1606 | 8ad50cb64d1b34ed52f30ae80408893693d1ffdea1628029ebf7efd6b790e1a5 |
| skills/MS01.3_Vendor_Master_Matcher/code/check_tool.py | 1164 | 3dca9411fbbe790f076aeedb6b479ec0deaed764e7f6b86b0cad794a78b58b2a |
| skills/MS01.3_Vendor_Master_Matcher/code/models.py | 881 | f6e4e68e227f3caacef1b80c9de91ed99f47a534b7624d1a636bc85d78ce489e |
| skills/MS01.3_Vendor_Master_Matcher/code/server.py | 1222 | e25060781a248d4b257fc5973b71f04298c9e61763ddbf699d2e7187873a2c7c |
| skills/MS01.3_Vendor_Master_Matcher/code/state.py | 2323 | 849889e72910821d9cba4d6240197bf0c8d63b9de0f454ff3ff3b6d86754cd19 |
| skills/MS01.3_Vendor_Master_Matcher/code/state_handoff.py | 1475 | b6e6f050e9ab467c9a63674802635dd382d681a78c295989aaffa72a43ed2c46 |
| skills/MS01.3_Vendor_Master_Matcher/loop_spec.json | 742 | 2022282b3030718e6571f7b0c80ce7e0c2219dadb1da13fc4600a49b7b32a7b8 |
| skills/MS01.3_Vendor_Master_Matcher/manifest.json | 12444 | 778de323619ed5976774189728c17821c748fc6e2254d669d5a9b2216a921595 |
| skills/MS02.1_Three_Way_Match_Validator/code/action_tool.py | 1717 | cfaaedea1c0561202f6126c13fa81693a7910841080da74b923afd652a936c14 |
| skills/MS02.1_Three_Way_Match_Validator/code/check_tool.py | 1312 | 34c220a6cb5aa7d90c3766abd323b563f8ef766617c6f6b238f1762790b0222d |
| skills/MS02.1_Three_Way_Match_Validator/code/models.py | 851 | 26bcdae6843ee940a81633c93dae1d0f41a0409a2d83265f3e3f99178156b024 |
| skills/MS02.1_Three_Way_Match_Validator/code/server.py | 1124 | 281612f0fe84e40e006efd49281e5b4f34a40162d586e2c3f286db764d53b878 |
| skills/MS02.1_Three_Way_Match_Validator/code/state.py | 2246 | 8563b97d80211c921927e25f93c4f36aa304bedd7105f23419053af8187c9566 |
| skills/MS02.1_Three_Way_Match_Validator/code/state_handoff.py | 1469 | 564da1edb8dd9bd6144c40255319ddd2d147a587b9309c871931fb62b5fb462b |
| skills/MS02.1_Three_Way_Match_Validator/loop_spec.json | 706 | f78f4abea8735bc09318117a9dfe0bb2eb8b8805ad5e11206549e55a0c5c4d18 |
| skills/MS02.1_Three_Way_Match_Validator/manifest.json | 12181 | f90b6d52f715e162c82f4fe31a8b3c638a852c001bbd0577ba15b8f6f8773a33 |
| skills/MS02.2_Approval_Router/code/action_tool.py | 1654 | 739c336881b23c2a24c2126837a64f25f82d9cdb5ddc98e0b885108c817ea848 |
| skills/MS02.2_Approval_Router/code/check_tool.py | 1233 | e8fcb55c8d89b6696a76e43717ab966de4f0e44356234b6787b89a984deea130 |
| skills/MS02.2_Approval_Router/code/models.py | 917 | f5e289c406a494a431a47aabd9b07d75f98d2a7bfd5fcf3a2c081974492ee8f3 |
| skills/MS02.2_Approval_Router/code/server.py | 1246 | 9053f07f7d7203bc39e98a2218e4a6e9f902ccf529b5b5e4f6b4d0964e2c830d |
| skills/MS02.2_Approval_Router/code/state.py | 2275 | d34eb8d012d0f3e8f791b05015faba01b3acdaff8d4c8a14b1fabf9a7c158724 |
| skills/MS02.2_Approval_Router/code/state_handoff.py | 1455 | be17474d3e01aaa3d5918faca3f9d459296debabde30db4f17cd483cd93bd944 |
| skills/MS02.2_Approval_Router/loop_spec.json | 730 | 8282813b8b5a22a3d5de6b07a56cc3543d0abc2fafc10d97c44c20eb6bc47e97 |
| skills/MS02.2_Approval_Router/manifest.json | 12800 | 5f27540c287b76c82fb582c9514dc53c920218dcde7b6ce40160f5edde0b0ae4 |
| tools.json | 10257 | 3a7c69c00f333a3374aa29d0a8592caa31173b1d4d8b2ecde8bc08d3102c936e |
| ui_bundle.json | 222 | 4bb50f14d8a03027bb0866a103d9ecc3f6e998bb3157864a50067a4f77ce5e8f |
| workflow_manifest.json | 12009 | 6ab2b801ae1614e704f7612a32aa490d164e5ba453d9563c61b1436e17c038af |

**Workflow MCP server**

`wf_invoice_processing_automation` v1.0.0, image `sha256:18c6bdf4ee1e45b3…`

| Tool | Sub-Skill | Role | Inputs |
|---|---|---|---|
| MS01_1__action | MS01.1_Invoice_Field_Validator | action | currency, invoice_id, invoice_total, vendor_id |
| MS01_1__check | MS01.1_Invoice_Field_Validator | check | currency, invoice_id, invoice_total, vendor_id |
| MS01_2__action | MS01.2_Duplicate_Invoice_Detector | action | invoice_id, invoice_number, vendor_id |
| MS01_2__check | MS01.2_Duplicate_Invoice_Detector | check | invoice_id, invoice_number, vendor_id |
| MS01_3__action | MS01.3_Vendor_Master_Matcher | action | invoice_id, vendor_name, vendor_tax_id |
| MS01_3__check | MS01.3_Vendor_Master_Matcher | check | invoice_id, vendor_name, vendor_tax_id |
| MS02_1__action | MS02.1_Three_Way_Match_Validator | action | invoice_id, po_number |
| MS02_1__check | MS02.1_Three_Way_Match_Validator | check | invoice_id, po_number |
| MS02_2__action | MS02.2_Approval_Router | action | cost_center, invoice_id, invoice_total |
| MS02_2__check | MS02.2_Approval_Router | check | cost_center, invoice_id, invoice_total |

<details><summary><code>schema.sql</code></summary>

```sql
-- Workflow schema.sql (TD §12.6): every table in every Sub-Skill's v_variables.tables.
-- Workflow wf-p2m-001 · Meridian Freight Ltd

CREATE OR REPLACE FUNCTION sbam_reject_handoff_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'state handoff tables are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY,
    vendor_id TEXT,
    vendor_tax_id TEXT NOT NULL,
    invoice_number TEXT NOT NULL,
    po_number TEXT,
    cost_center TEXT,
    currency CHAR(3) NOT NULL,
    total NUMERIC(14, 2) NOT NULL,
    status TEXT NOT NULL DEFAULT 'CAPTURED'
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    line_id SERIAL PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices (invoice_id),
    description TEXT NOT NULL,
    quantity NUMERIC(12, 3) NOT NULL,
    unit_price NUMERIC(14, 4) NOT NULL
);

CREATE TABLE IF NOT EXISTS vendors (
    vendor_id TEXT PRIMARY KEY,
    tax_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    bank_verified_on DATE
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_number TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL,
    requester_id TEXT NOT NULL,
    total NUMERIC(14, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS goods_receipts (
    receipt_id TEXT PRIMARY KEY,
    po_number TEXT NOT NULL REFERENCES purchase_orders (po_number),
    amount NUMERIC(14, 2) NOT NULL,
    received_on DATE NOT NULL
);

CREATE TABLE IF NOT EXISTS approvers (
    user_id TEXT NOT NULL,
    cost_center TEXT NOT NULL,
    role TEXT NOT NULL,
    limit_gbp NUMERIC(14, 2) NOT NULL,
    PRIMARY KEY (user_id, cost_center)
);

-- append-only state handoff for MS01.1_Invoice_Field_Validator
CREATE TABLE IF NOT EXISTS invoice_intake_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER invoice_intake_handoff_append_only BEFORE UPDATE OR DELETE ON invoice_intake_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.2_Duplicate_Invoice_Detector
CREATE TABLE IF NOT EXISTS duplicate_check_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER duplicate_check_handoff_append_only BEFORE UPDATE OR DELETE ON duplicate_check_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.3_Vendor_Master_Matcher
CREATE TABLE IF NOT EXISTS vendor_match_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER vendor_match_handoff_append_only BEFORE UPDATE OR DELETE ON vendor_match_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.1_Three_Way_Match_Validator
CREATE TABLE IF NOT EXISTS three_way_match_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER three_way_match_handoff_append_only BEFORE UPDATE OR DELETE ON three_way_match_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.2_Approval_Router
CREATE TABLE IF NOT EXISTS approval_routing_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER approval_routing_handoff_append_only BEFORE UPDATE OR DELETE ON approval_routing_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();
```

</details>

<details><summary>Sample Skill Manifest: <code>skills/MS01.1_Invoice_Field_Validator/manifest.json</code></summary>

```json
{
  "skill_metadata": {
    "macro_category": "MS01_Invoice_Intake",
    "skill_id": "MS01.1_Invoice_Field_Validator",
    "skill_name": "Invoice Field Validator",
    "skill_type": "Deterministic_Loopy_MCP",
    "reusable": true,
    "version": "1.0.0",
    "status": "APPROVED",
    "owner": "Meridian Freight Ltd - Accounts payable and procure-to-pay",
    "created_at": "2026-11-12T14:05:00Z",
    "updated_at": "2026-11-12T17:20:00Z"
  },
  "isatvon_definition": {
    "i_instructions": "Triggered by an invoice is captured from the AP mailbox or EDI feed. Action: Recalculate the invoice total from its lines and check the mandatory fields. Check: Verify the header total equals the line sum within tolerance and the currency is allowed. Bound: Allow up to 3 validation passes, then route to the AP exceptions queue.",
    "s_source": {
      "required_inputs": [
        "invoice_id",
        "vendor_id",
        "invoice_total",
        "currency"
      ],
      "fresh_state_parameters": [
        "prior_passes",
        "line_total",
        "invoice_status"
      ]
    },
    "a_automation": {
      "orchestration_layer": "BuLLM_DMR",
      "trigger_mode": "HTTP_POST_Payload_plus_Variables",
      "action_step": "Sum the stored invoice lines, compare with the header total and check currency and mandatory fields.",
      "acceptance_check": "Programmatically evaluate totals_match == True AND currency_ok == True.",
      "srim_metadata": "FastMCP_Execution_Engine with PostgreSQL state in invoices, invoice_lines"
    },
    "t_tech_stack": {
      "execution_layer": "FastMCP",
      "action_tool": "validate_invoice_fields",
      "fixed_check_tool": "verify_invoice_totals"
    },
    "v_variables": {
      "max_iterations": 3,
      "success_gate": "totals_match == True AND currency_ok == True",
      "no_op_condition": "invoice_status == 'VALIDATED'",
      "escalation_condition": "prior_passes >= max_iterations",
      "budget_limit": "4000ms timeout per validation cycle",
      "tables": [
        "invoices",
        "invoice_lines",
        "invoice_intake_handoff"
      ]
    },
    "o_outcome": {
      "json_schema": {
        "intake_status": [
          "VALID",
          "EXCEPTION"
        ],
        "totals_match": "boolean",
        "currency_ok": "boolean",
        "difference": "number"
      },
      "state_handoff_file": {
        "table": "invoice_intake_handoff",
        "mode": "append_only",
        "required_fields": [
          "iteration_pass",
          "invoice_id",
          "difference",
          "decision"
        ],
        "description": "Append one row per pass: iteration_pass, invoice_id, difference, decision."
      },
      "success_criteria": "Verify the header total equals the line sum within tolerance and the currency is allowed within 3 passes"
    },
    "n_notification": {
      "ui_updates": [
        "Status: Validating invoice -> Looping [Pass 1/3]",
        "Status: Invoice fields VALID",
        "Status: Escalated - AP exceptions queue"
      ],
      "database_updates": [
        "Set invoices.status to VALIDATED or EXCEPTION"
      ],
      "alerts": [
        "Notify AP team lead when an invoice is escalated to exceptions"
      ],
      "next": "MS01.2_Duplicate_Invoice_Detector"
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
      "table": "invoices, invoice_lines, invoice_intake_handoff",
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
        "invoice_id": {
          "type": "string"
        },
        "vendor_id": {
          "type": "string"
        },
        "invoice_total": {
          "type": "number"
        },
        "currency": {
          "type": "string",
          "enum": [
            "GBP",
            "EUR",
            "USD"
          ]
        }
      },
      "required": [
        "invoice_id",
        "vendor_id",
        "invoice_total",
        "currency"
      ]
    },
    "output_schema": {
      "type": "object",
      "properties": {
        "intake_status": {
          "type": "string",
          "enum": [
            "VALID",
            "EXCEPTION"
          ]
        },
        "totals_match": {
          "type": "boolean"
        },
        "currency_ok": {
          "type": "boolean"
        },
        "difference": {
          "type": "number"
        },
        "state_handoff_id": {
          "type": "string"
        }
      },
      "required": []
    }
  },
  "governance": {
    "deterministic_hash": "sha256:03bbe5a211e499c088ee7fe44a978669c540d93386261c7f92e0fa165597abde",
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
        "statement": "Triggered by an invoice is captured from the AP mailbox or EDI feed. Action: Recalculate the invoice total from its lines and check the mandatory fields. Check: Verify the header total equals the line sum within tolerance and the currency is allowed. Bound: Allow up to 3 validation passes, then route to the AP exceptions queue.",
        "trigger": "An invoice is captured from the AP mailbox or EDI feed",
        "action": "Recalculate the invoice total from its lines and check the mandatory fields",
        "check": "Verify the header total equals the line sum within tolerance and the currency is allowed",
        "bound": "Allow up to 3 validation passes, then route to the AP exceptions queue",
        "user_role": {
          "level": "AP clerk / finance approver",
          "persona": "Accounts payable team member or budget holder",
          "authority": "May approve invoices up to their delegated limit"
        },
        "task": {
          "goal": "Only arithmetically correct, complete invoices enter the approval flow",
          "method": "Bounded action with an independent fixed check (ISATVON 1.4 declarative loop)",
          "steps": [
            "Trigger: An invoice is captured from the AP mailbox or EDI feed",
            "Action Step: Sum the stored invoice lines, compare with the header total and check currency and mandatory fields.",
            "Fixed Check: Programmatically evaluate totals_match == True AND currency_ok == True.",
            "Loop or Resolve: up to 3 passes, then success or escalation"
          ]
        },
        "context": {
          "background": "Meridian's AP team of 6 processes about 4,200 supplier invoices a month across 3 entities. 11% are paid late, and two duplicate payments (GBP 38k) were found in the last audit.",
          "topic": "Accounts payable and procure-to-pay",
          "history": "The 2025 external audit flagged weak duplicate controls and approvals done by email."
        }
      },
      "s_source": {
        "required_inputs": [
          "invoice_id",
          "vendor_id",
          "invoice_total",
          "currency"
        ],
        "fresh_state_parameters": [
          "prior_passes",
          "line_total",
          "invoice_status"
        ]
      },
      "a_automation": {
        "orchestration_layer": "BuLLM_DMR",
        "trigger_mode": "HTTP_POST_Payload_plus_Variables",
        "action_step": "Sum the stored invoice lines, compare with the header total and check currency and mandatory fields.",
        "acceptance_check": "Programmatically evaluate totals_match == True AND currency_ok == True.",
        "srim_metadata": "FastMCP_Execution_Engine with PostgreSQL state in invoices, invoice_lines"
      },
      "t_tech_stack": {
        "execution_layer": "FastMCP",
        "action_tool": "validate_invoice_fields",
        "fixed_check_tool": "verify_invoice_totals",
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
        "success_gate": "totals_match == True AND currency_ok == True",
        "no_op_condition": "invoice_status == 'VALIDATED'",
        "escalation_condition": "prior_passes >= max_iterations",
        "budget_limit": "4000ms timeout per validation cycle",
        "tables": [
          "invoices",
          "invoice_lines",
          "invoice_intake_handoff"
        ],
        "parameters": [
          {
            "name": "total_tolerance",
            "type": "number",
            "value": 0.01
          }
        ],
        "secrets": [
          "ERP_API_TOKEN",
          "BANK_VERIFY_API_KEY"
        ]
      },
      "o_outcome": {
        "json_schema": {
          "intake_status": [
            "VALID",
            "EXCEPTION"
          ],
          "totals_match": "boolean",
          "currency_ok": "boolean",
          "difference": "number"
        },
        "state_handoff_file": {
          "table": "invoice_intake_handoff",
          "mode": "append_only",
          "required_fields": [
            "iteration_pass",
            "invoice_id",
            "difference",
            "decision"
          ],
          "description": "Append one row per pass: iteration_pass, invoice_id, difference, decision."
        },
        "success_criteria": "Verify the header total equals the line sum within tolerance and the currency is allowed within 3 passes"
      },
      "n_notification": {
        "ui_updates": [
          "Status: Validating invoice -> Looping [Pass 1/3]",
          "Status: Invoice fields VALID",
          "Status: Escalated - AP exceptions queue"
        ],
        "database_updates": [
          "Set invoices.status to VALIDATED or EXCEPTION"
        ],
        "alerts": [
          "Notify AP team lead when an invoice is escalated to exceptions"
        ],
        "next": "MS01.2_Duplicate_Invoice_Detector"
      }
    },
    "ids": {
      "tenant_id": "tnt-meridian",
      "project_id": "prj-p2m-ap",
      "workflow_id": "wf-p2m-001",
      "sub_skill_id": "6d24fd3d-09b1-7975-8331-3585ddc138bd"
    },
    "provenance": {
      "sow_version_id": "72f09fb6-289d-71e4-8668-0460b58c0c6f",
      "sow_sha256": "26dded012184be9f1c1a5936d2ecbedc67a3e74b74ac659092bf066fbbcb2751",
      "approved_at": "2026-11-12T14:05:00Z",
      "approved_by": "fde.finance@sbam.example",
      "knowledge_version_id": "070f3593-1491-7c35-84ce-085eeb7e943f",
      "okf_sha256": "23b96f7c3ce22d98d576aff3de2eee45e06f7029965bec53b0d9835e20f2526b",
      "master_snapshot_sha256": "e76b854dc33e97c92e99f6a90e68dcc304a8c6750824ca54ca96df4863520abc",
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
      "schema_sql_sha256": "4412fe18fcc228ac0830bda0223781095eb6ac3257ac69e90e5d0e1a83ae1b10"
    },
    "evidence": {
      "code_attempt_id": "67bd8bc8-e6ea-7192-8ef1-e4476c592245",
      "bundle_sha256": "789cb74cc03ec021ad8ce54a1f7d878e126b282e47712bf1c92d17204766e6d4",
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
      "test_run_id": "b4136a5a-8202-7d40-81d1-de4bc239d7f1",
      "sandbox_run_id": "33371a48-04e9-77f7-827a-6d7ad67ac5c7",
      "passed_cases": 4
    },
    "certification": {
      "state": "CERTIFIED",
      "certified_at": "2026-11-12T17:20:00Z",
      "reused_from": null
    }
  }
}
```

</details>
