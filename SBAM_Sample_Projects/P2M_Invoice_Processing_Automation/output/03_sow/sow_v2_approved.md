# Statement of Work - Accounts Payable Invoice Processing Automation

Client: **Meridian Freight Ltd** · Version 2 (approved) · SHA-256 `26dded012184be9f1c1a5936d2ecbedc67a3e74b74ac659092bf066fbbcb2751`

## 1. Overview

Meridian Freight Ltd (Logistics and freight forwarding). Objective: Take supplier invoices from intake to an approved, three-way-matched payment request with no manual keying and a complete audit trail. Background: Meridian's AP team of 6 processes about 4,200 supplier invoices a month across 3 entities. 11% are paid late, and two duplicate payments (GBP 38k) were found in the last audit. History: The 2025 external audit flagged weak duplicate controls and approvals done by email.


_Citations: chk-01-000, chk-02-000_

## 2. Users and authority

Accounts payable team member or budget holder. Authority: May approve invoices up to their delegated limit.


_Citations: chk-01-001, chk-01-000_

## 3. Scope

In scope: Invoice Intake; Payment Approval. Out of scope: items listed as exclusions or out of scope in the client documents.


_Citations: chk-02-000_

## 4. Modules

- **SOW-4.1 Invoice Intake** (AG-FIN-01): Validates captured invoice data, blocks duplicates and matches the supplier to the vendor master.
- **SOW-4.2 Payment Approval** (AG-FIN-02): Three-way matches invoices to purchase orders and goods receipts, then routes them to the right approver.

_Citations: chk-01-000, chk-02-000_

## 5. Features


### SOW-5.1.1 Invoice Field Validator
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

### SOW-5.1.2 Duplicate Invoice Detector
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

### SOW-5.1.3 Vendor Master Matcher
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

### SOW-5.2.1 Three-Way Match Validator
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

### SOW-5.2.2 Approval Router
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

## 6. Data and integrations

Tables: approvers, goods_receipts, invoice_lines, invoices, purchase_orders, vendors
Secrets (names only): ERP_API_TOKEN, BANK_VERIFY_API_KEY

_Citations: chk-01-002, chk-07-000_

## 7. Rules and constraints

Rules: RULE-AP-001, RULE-AP-002, RULE-AP-003, RULE-AP-004, RULE-AP-005, RULE-AP-006

_Citations: chk-03-000, chk-01-001_

## 8. Deliverables and acceptance

One certified, frozen Workflow (version 1.0.0): every Sub-Skill passes AST and static gates and at least 3 loop scenarios; export package with manifests, code, schema.sql and evidence.


_Citations: chk-01-001_

## 9. Assumptions and open points

Secrets are supplied by the client as project connections (never in code). Runtime deployment to SRIM is out of SBAM scope.


_Citations: chk-02-001_
