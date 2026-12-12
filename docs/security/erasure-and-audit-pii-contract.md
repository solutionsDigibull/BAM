# Erasure + audit-PII authority CONTRACT (RED, a37f03, 2026-12-12)

Status: **POSTED.** Foundation: `identity/erasure.py::erase_user`, `identity/keycloak_erasure.py`,
`identity/repositories/erasure.py`, append-only `audit_log`, and the open encryption design in
`docs/security/audit-2026-12-07-traceability.md`. Reusable: a conforming erasure/PII-minimization writer is
AMBER; a NEW erasure/override routine, legal-hold override, or audit-schema change is RED.

## The authority
Right-to-erasure of ONE person's membership of ONE tenant (`erase_user`, audit R8) is an operator tool that
destroys personal data. It is privilege-/data-destroying and cross-system (DB + Keycloak), so it is RED.

## Invariants (non-negotiable)
ER1. **Gated on prior DEACTIVATION.** Erasure refuses unless the membership is already DEACTIVATED
     (deactivation ended access + sessions first; erasure is a deliberate second step). Never erase an ACTIVE
     or INVITED membership.
ER2. **Global-identity safety.** The Keycloak account is deleted only when this was the account's LAST live
     membership; an account still in another tenant is KEPT (one global identity; another tenant's data is not
     this tenant's to remove). Cross-tenant blast radius = zero.
ER3. **No half-erasure; external effect ordered and fail-stop.** The Keycloak account deletion (the external
     effect) happens and, on failure, STOPS everything — nothing is half-erased. The DB scrub (mirror
     address/name/subject/roles, project assignments, this tenant's invitations, queued mail to the address)
     and the single no-PII audit row follow. Exactly-once and idempotent: re-running erasure on an
     already-erased membership is a no-op, not a second deletion.
ER4. **Append-only audit is NOT rewritten.** `audit_log` is append-only (tamper evidence); earlier rows
     (`USER_INVITED`, `USER_EMAIL_CHANGED`) that hold the address are NOT edited or deleted by erasure. The
     erasure audit row itself carries NO personal data.
ER5. **Audit-PII minimization at WRITE.** Audit rows carry the minimum identifying data for traceability
     (actor id, entity id, action, correlation) — never secrets, tokens, or bulk PII in `before/after`. PII
     that erasure cannot later remove (append-only) must not be written to the audit in the first place beyond
     what R8 traceability requires. The per-person field-encryption option (encrypt the address so erasure can
     destroy the key) is the sanctioned path IF stronger erasure of audit PII is required — that is a NEW
     authority (key custody + crypto-erase) and comes to RED before implementation.
ER6. **Tenant-fenced, operator-authorized, under the write protocol.** Erasure runs as an authorized operator
     command (tenant fence, TARGET-LOCK-PROTOCOL, one commit with its audit) — a cross-tenant erase is
     impossible; the operator identity is re-checked under the lock.

## Legal holds (dependency state)
Founded only NARROWLY today: `email_outbox.legal_hold` (migration `0103`, ADR 0048) — a held row is NEVER
purged by retention, whatever its state/age (partial index excludes `legal_hold=true`). CONTRACT for the
founded piece: the retention sweeper (restricted_identity) MUST exclude `legal_hold` rows; setting/clearing a
hold is an authorized, audited write; erasure (ER3) MUST NOT scrub a legal-held row — a hold OVERRIDES erasure
and retention. A GENERAL legal-hold authority (holds across entities, hold-override of erasure platform-wide,
legal-hold custody) is **NOT YET FOUNDED** (no cross-entity legal_holds table/routine) — dependency-blocked;
that contract is deferred and returns to RED when its foundation lands. Do not build a general hold authority
against this doc.

## RED / AMBER
NEW erasure/crypto-erase/override routine, audit-log schema or append-only change, or a general legal-hold
authority = RED. A writer conforming to ER1–ER6 (and the narrow outbox legal-hold exclusion) with no new
routine/grant = AMBER.

## Mandatory tests
- Positive: DEACTIVATED membership, last live membership ⇒ Keycloak account deleted + DB scrubbed + one no-PII
  audit row; not last membership ⇒ account KEPT, only this tenant's data scrubbed.
- Negative/fail-closed: ACTIVE/INVITED ⇒ refused; Keycloak delete failure ⇒ nothing scrubbed (no
  half-erasure); cross-tenant erase ⇒ refused.
- Idempotent: re-run on an erased membership ⇒ no-op. Legal-held outbox row ⇒ never purged, never scrubbed.
- Audit: append-only earlier rows untouched; erasure row carries no PII.
