# Statement of Work - Staff Leave Request Automation

Client: **Brightleaf Dental Group** · Version 2 (approved) · SHA-256 `0dd0898054d561f5b6f2918de5cb434f439666d0e9e454ac7bb6d09953aaf036`

## 1. Overview

Brightleaf Dental Group (Healthcare (dental clinics)). Objective: Validate staff leave requests against policy and balances, then notify the approver, with a full audit trail. Background: Brightleaf runs 4 dental clinics with 38 staff. Leave is requested by email and tracked in a spreadsheet; double-booked chairs and over-drawn balances happen monthly. History: A clinic closed for a day in March because three hygienists were on leave at once.


_Citations: chk-01-000, chk-02-000_

## 2. Users and authority

Dental hygienist or receptionist requesting time off. Authority: May request leave for themselves only.


_Citations: chk-03-000_

## 3. Scope

In scope: Leave Request Management. Out of scope: items listed as exclusions or out of scope in the client documents.


_Citations: chk-01-001_

## 4. Modules

- **SOW-4.1 Leave Request Management** (AG-HR-01): Checks each leave request against the leave policy and the employee's balance, then informs the approving manager.

_Citations: chk-01-000_

## 5. Features


### SOW-5.1.1 Leave Request Validator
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

### SOW-5.1.2 Leave Approval Notifier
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

## 6. Data and integrations

Tables: blackout_periods, leave_balances, leave_requests
Secrets (names only): SMTP_RELAY_PASSWORD

_Citations: chk-02-000_

## 7. Rules and constraints

Rules: RULE-HR-001, RULE-HR-002, RULE-HR-003

_Citations: chk-01-000, chk-01-001_

## 8. Deliverables and acceptance

One certified, frozen Workflow (version 1.0.0): every Sub-Skill passes AST and static gates and at least 3 loop scenarios; export package with manifests, code, schema.sql and evidence.


_Citations: chk-02-000_

## 9. Assumptions and open points

Secrets are supplied by the client as project connections (never in code). Runtime deployment to SRIM is out of SBAM scope.


_Citations: chk-02-001, chk-05-000_
