# RED review ledger (substitute reviewer)

The authoritative record of what the RED reviewer has reviewed and the verdict. The other three tracks —
implemented (builders), independently tested (c43bb1), runtime-accepted/integrated (191744) — live with their
owners; this file is only the "independently reviewed (RED)" column, so no one re-requests a review already
given. A verdict here is NOT integration: install of grants/routines and migration sequencing stay with the
central owner + 191744.

## Reviewed — APPROVED (with the conditions as stated; conforming impls pre-authorized)

| Item | Commit | Verdict | Key conditions held |
|---|---|---|---|
| Tenant-scope JOB run grants (migration 0110; create/capture/renew/revoke) | `e409a72a` → merged `0ec5a655`/`fcaa1677` | APPROVED | NULL project only for TENANT_DURABLE/USER_ATTRIBUTED; SESSION_BOUND needs a project (4 guards); tenant FK still pins tenant; a project member can never gain tenant scope; USER_ATTRIBUTED tenant-scope needs an ACTIVE sbam-admin origin re-checked every capture. Migration number owned by 191744. |
| C4 PRIVATE notification relay (contract) | `phase-c4-private-notification-authority-contract.md` | ACCEPTED (contract) | Actorless `run_private_relay` (no capture/lease, like the JOB authority); authority = committed intent + tenant fence + audit_id; type allowlist; FOR UPDATE SKIP LOCKED; exactly-once; NULL-project refused; cross-user write bounded to notifications derived from a tenant's own intent. |
| C4a relay impl + exposure | `9ac7bdd2` | APPROVED | PRIVATE UPDATE scoped to `notification_outbox(dispatched_at,attempts,last_error)` only; dispatch writes only notifications + delivery state; FOR-SHARE deviation (snapshot read, PRIVATE stays SELECT-only on project_members) accepted — see SF-12 for the read-boundary half. |
| Approval executor (APPROVAL branch of the provisioning routines) | `fe500add` | APPROVED | Literal `['sbam-admin']` only (super-admin structurally unreachable); source re-checked every call (CONSUMED, bound to op.source_id, snapshot equal, initiating admin ACTIVE sbam-admin, tenant ACTIVE/org); PROMOTE keyed on immutable target_user_id, append-only, no adoption; FDE branch byte-identical; exposures: account_approvals SELECT + users UPDATE(portal_roles), both TO the provisioning owner. |
| SF-12 notification read-boundary re-check | `b0b4c259` | APPROVED (fix) | `_entitled` mirrors `recipients()`; project rows gated on live membership/role at read; relay unchanged/lock-free; mark_read safely unfiltered. Register: Fixed, awaiting c43bb1. |
| CREATE admin e2e (`ax07`) | `b0b4c259` | ACCEPTED | Acceptance alone provisions nothing; discovery releases; executor → one ACTIVE sbam-admin; token replay = one 404. |

## Writer-migration reviews (reusable contract: `writer-migration-contract.md`)
| Batch | Verdict |
|---|---|
| **authority (9)** | APPROVED (2026-12-12, builder c51a8e classified, 518a07 reviewed). A (session_transactions::Coordinator.execute, session_mutations::apply, authentication_commit::execute/_before_commit) = EXEMPT (the joined-command mechanism itself). B (session_gate::admit/_admit_operator/_admit_account) = restricted_identity (run the reviewed admit routines on the fixed LOGIN; PG tests required). C (enrollment::_stage_lineage) = EXEMPT conditional on call-graph confirmation. D (revocation::SqlSessionRevocations.revoke) = EXEMPT-with-reason (verified `main.py:177` NoRevocations substitution + boot-enforced session_enforcement under routing/joined; pinning test MANDATORY). Zero new routines/grants; zero left "joined". |
| privileged_admin / customer_command / tenant_job / derived_publication / platform_maintenance / primitive | AMBER per the writer-migration contract — pre-authorized; conforming batches land with tester-verified PG tests + writers.json deltas (518a07 applies). |
| **Implementation-pattern spec (all statuses)** | APPROVED ONCE (a37f03, 2026-12-12) — `writer-migration-patterns.md`. The binding security shape per status: fixed restricted LOGIN + C0 credential receipt; in-transaction authority recheck (no historical ALLOW) + late-expiry rollback; tenant/project RLS isolation; TARGET-LOCK-PROTOCOL R2→R5 ordering + FOR NO KEY UPDATE declared up front + revocation serialization; one-commit business+audit+lease+journal, outbox not inline; idempotency key+digest, unknown-commit surfaced; commit-first saga + source-epoch publication fence; mandatory positive/negative/concurrency PG tests + evidence bar (§9). Conforming writer = AMBER; deviation / new SECURITY DEFINER routine / new grant / new RLS / R0-R1-financial write = RED (patterns §10). |

### Tracked conditions (become RED again if triggered)
- authentication_commit execute/_before_commit and enrollment _stage_lineage are exempt ONLY while authentication-staging has no HTTP route. When routed, they become joined steps — return to RED. (No such route is wired or imminently queued as of 2026-12-12.)

## Open RED gates (route to the reviewer when ready — do NOT build ahead without the contract)
- **B: users-mirror login** (`SqlUserDirectory.sync/_insert/_refresh`, `repository.update_user_if`). Contract requirements FIXED by a37f03 — `docs/security/users-mirror-login-contract.md`. Finding (confirmed by 518a07): `INVITED→ACTIVE` activation on first request is NOT gated on Keycloak `email_verified` for the non-provisioning (invite-accept/admin-invite) path; `_insert` only incidentally blocked under routing. Requirements R1–R5: activation gated on `email_verified` AND eligible invitation/provisioning state in one conditional UPDATE; fail-closed row stays INVITED and returns no roles; `_insert` explicitly refused under routing; shape = new `bam_auth.mirror_login_v1` SECURITY DEFINER routine. **Concrete DDL + grants + PG tests pending builder (c51a8e) submission and RED sign-off before build lands** (new SECURITY DEFINER routine is RED).
- **SF-13 policy switch.** Turning ON "admin creation requires an approval": the generic invite + `POST /admin/users/invite` must REFUSE `sbam-admin` without an approval, with their own tests. Privilege-boundary change; sequence AFTER the executor is integrated + green. Tracked in the findings register (SF-13).
- **Finance authority contract (NEXT RED deliverable).** Financial (7) writers held until posted: financial_reservations (reserve/transition/_append), accounting/ledger (submit/_conflict), metering (ingest/_quarantine). Foundation exists (migrations 0094 financial_reservations, 0095 llm_admission, 0096 terminal_finance). To be written from the builder's financial(7) classification (same flow as authority(9)); conforming financial writers become AMBER once posted.
- **Finance authority contracts.** Restricted financial writers, the actual admission gateway, reservations, quotas, provider verification, metering, accounting, reconciliation — any new authority contract or privilege-granting write here is RED, reviewed once then conforming impls pre-authorized.
- **Audit PII separation / erasure / legal holds / recovery authority / publication fencing.** Each new authority routine or privilege-granting write (especially erasure and legal-hold overrides, and recovery-fence authority) is RED.
- **New C4b authority routines.** C4b lineage mechanics are AMBER (migrations + writers conforming to the `llm_derivatives` retire-by-source machinery); only a NEW authority routine in that work returns to RED.

## Standing pre-authorizations (AMBER — proceed, tester verifies, no per-item RED round)
- Callers of the approved tenant-scope JOB grant routines that add no privilege-granting write (e.g. tenant-wide masters).
- C4a JOB-side intent appends to `notification_outbox` (ids/counts only, audit_id = the fenced activity's row).
- C4b lineage migrations + writers conforming to the existing retire-by-source + source-epoch-fence machinery.
- C4c holder-bound reads reusing the existing signed-link `(user, session, tenant)` binding.
