# Brightleaf Dental Group - Leave Automation Requirements

## 1. Background

Brightleaf Dental Group operates 4 clinics (Kingsway, Riverside, Old Town, Meadowbank) with 38 staff: dentists, hygienists, nurses and receptionists.

Leave is requested by email to the clinic manager and tracked in a shared spreadsheet. Balances go negative and chairs are left unstaffed.

## 2. Business goals

- Every leave request is checked against the leave policy and the employee's balance before a manager sees it.

- Managers receive one clear approval email per valid request.

- HR has an audit trail of every decision for the annual HR audit.

## 3. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR-01 | Validate requested days against the employee's available balance (unpaid leave needs no balance) | Must |
| FR-02 | Reject requests longer than 15 consecutive working days (policy section 4.2) | Must |
| FR-03 | Reject requests that overlap a clinic blackout period (e.g. CQC inspection weeks) | Must |
| FR-04 | Escalate to the HR manager when a request still fails after 3 checks | Must |
| FR-05 | Email the approving clinic manager once per valid request; addresses must be on brightleaf-dental.example | Must |
| FR-06 | Never email the same request twice | Should |

## 4. Non-functional requirements

- Decision within 3 seconds per validation cycle.

- Audit records must be append-only and kept 6 years.

- Staff personal data stays in the UK region.

## 5. Out of scope

Payroll integration, rota planning and mobile app.
