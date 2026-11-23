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

| Area | Criterion |
|---|---|
| Duplicates | Zero duplicate invoices reach approval in UAT pack of 300 |
| Matching | Variance >2% escalates to procurement |
| Routing | 100% of invoices routed to an approver with authority; SoD conflicts escalate |

## 6. Assumptions

ERP API available in the test tenant from 10 Nov. Bank verification API key supplied as a secret.
