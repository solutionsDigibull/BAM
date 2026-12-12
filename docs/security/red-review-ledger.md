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

## Open RED gates (route to the reviewer when ready — do NOT build ahead without the contract)
- **SF-13 policy switch.** Turning ON "admin creation requires an approval": the generic invite + `POST /admin/users/invite` must REFUSE `sbam-admin` without an approval, with their own tests. Privilege-boundary change; sequence AFTER the executor is integrated + green. Tracked in the findings register (SF-13).
- **Finance authority contracts.** Restricted financial writers, the actual admission gateway, reservations, quotas, provider verification, metering, accounting, reconciliation — any new authority contract or privilege-granting write here is RED, reviewed once then conforming impls pre-authorized.
- **Audit PII separation / erasure / legal holds / recovery authority / publication fencing.** Each new authority routine or privilege-granting write (especially erasure and legal-hold overrides, and recovery-fence authority) is RED.
- **New C4b authority routines.** C4b lineage mechanics are AMBER (migrations + writers conforming to the `llm_derivatives` retire-by-source machinery); only a NEW authority routine in that work returns to RED.

## Standing pre-authorizations (AMBER — proceed, tester verifies, no per-item RED round)
- Callers of the approved tenant-scope JOB grant routines that add no privilege-granting write (e.g. tenant-wide masters).
- C4a JOB-side intent appends to `notification_outbox` (ids/counts only, audit_id = the fenced activity's row).
- C4b lineage migrations + writers conforming to the existing retire-by-source + source-epoch-fence machinery.
- C4c holder-bound reads reusing the existing signed-link `(user, session, tenant)` binding.
