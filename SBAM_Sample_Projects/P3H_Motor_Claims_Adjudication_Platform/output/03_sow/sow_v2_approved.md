# Statement of Work - Motor Claims Intake, Fraud Screening and Adjudication Platform

Client: **Aurelia Mutual Insurance** · Version 2 (approved) · SHA-256 `6e63ad132cadd4d15b4cdeb9d8c2304b9bb93d4ed8144b7d0991b30438e3ee75`

## 1. Overview

Aurelia Mutual Insurance (Insurance (motor, personal lines)). Objective: Automate motor claims from first notice of loss to settlement payment: intake validation, coverage, fraud screening, damage and payout adjudication, adjuster routing and claimant communication, under FCA Consumer Duty and GDPR constraints. Background: Aurelia handles 61,000 motor claims a year with 140 handlers. Average cycle time is 19 days against a 10-day target; 3.4% of paid claims are later found fraudulent; complaint volumes about slow settlement rose 22% last year. History: A 2025 FCA thematic review asked Aurelia to evidence fair-value outcomes and consistent settlement decisions.


_Citations: chk-01-000_

## 2. Users and authority

Motor claims team member working the claim queue. Authority: May settle claims up to their delegated authority; fraud referrals go to SIU.


_Citations: chk-01-001, chk-02-000_

## 3. Scope

In scope: Claim Intake; Fraud Screening; Claim Adjudication; Settlement and Communication. Out of scope: items listed as exclusions or out of scope in the client documents.


_Citations: chk-10-000, chk-10-001_

## 4. Modules

- **SOW-4.1 Claim Intake** (AG-CLM-01): Validates first notice of loss (FNOL) data and confirms the policy covers the loss.
- **SOW-4.2 Fraud Screening** (AG-SIU-01): Scores each claim against the fraud rules catalogue and checks for duplicate or linked claims.
- **SOW-4.3 Claim Adjudication** (AG-CLM-02): Validates repairer estimates, calculates the payout and routes complex claims to the right adjuster.
- **SOW-4.4 Settlement and Communication** (AG-CLM-03): Issues payment instructions for settled claims and keeps the claimant informed.

_Citations: chk-01-000, chk-01-001, chk-01-002, chk-02-000_

## 5. Features


### SOW-5.1.1 FNOL Intake Validator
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

### SOW-5.1.2 Policy Coverage Verifier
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

### SOW-5.2.1 Fraud Rule Scorer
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

### SOW-5.2.2 Duplicate Claim Detector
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

### SOW-5.3.1 Damage Estimate Validator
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

### SOW-5.3.2 Payout Calculator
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

### SOW-5.3.3 Adjuster Assignment Router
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

### SOW-5.4.1 Settlement Payment Instructor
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

### SOW-5.4.2 Claimant Notification Dispatcher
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

## 6. Data and integrations

Tables: adjusters, claim_fields, claimants, claims, fnol_required_fields, fraud_rule_hits, fraud_rule_runs, fraud_rules, handlers, message_templates, payees, payment_instructions, policies, repairer_rates, vehicles
Secrets (names only): CLAIMS_CORE_API_TOKEN, FRAUD_BUREAU_API_KEY, PAYMENT_GATEWAY_KEY, NOTIFY_SMS_API_KEY

_Citations: chk-01-002, chk-05-000_

## 7. Rules and constraints

Rules: RULE-CLM-001, RULE-CLM-002, RULE-CLM-004, RULE-CLM-005, RULE-CLM-006, RULE-CLM-007, RULE-FCA-001, RULE-FCA-002, RULE-FIN-001, RULE-GDPR-001, RULE-GDPR-002, RULE-SIU-001, RULE-SIU-002, RULE-SIU-003

_Citations: chk-01-001, chk-01-002_

## 8. Deliverables and acceptance

One certified, frozen Workflow (version 1.0.0): every Sub-Skill passes AST and static gates and at least 3 loop scenarios; export package with manifests, code, schema.sql and evidence.


_Citations: chk-02-000_

## 9. Assumptions and open points

Secrets are supplied by the client as project connections (never in code). Runtime deployment to SRIM is out of SBAM scope.


_Citations: chk-01-000_
