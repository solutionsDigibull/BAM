# BAM completion decision register (a37f03, 2026-12-13 — 48-72h runway to Dec 15-16)

Pre-approvals for the next 24h so the builder proceeds autonomously on AMBER and I review only by delta /
at the RED gates. References the existing contracts (no re-derivation). Baseline `673293a5` (head 0115, gate
934/0), backlog **158**. Supersedes nothing; indexes the live decisions.

## A. PRE-APPROVED (AMBER — build + commit per batch; I land via writers.json delta + tester evidence, no per-item RED)
Each conforms to an already-reviewed pattern; a writer that DEVIATES (§10 writer-migration-patterns) or adds a
new routine/grant/RLS is RED (section B).

| Batch | Approved pattern (contract) | Non-negotiable invariants | Verification each batch |
|---|---|---|---|
| ingest Bar-2 (scan/type_detection/parsing/relevance/attachments/_register/master_documents) | `run_fenced`/`fenced_rerun` (job-authority, a6-lineage) | run-grant fence per call; SF-F5 deployed fail-closed; tenant-confined rolled-back replay; children resolve to a grant (lineage register/bind or system grant) or refuse | PG positive+replay + revoked/archived/stale-generation⇒0 writes (per stage; reuse rf01-04 proof for the shared wrapper) |
| system-start roots (start_waiting, derived_sweep, ingest start) | `mint_system_job_grant_v1` (0115) | scope-catalog-bounded, recovery-fenced, no re-mint of revoked/user-attributed; per-tenant iteration for sweeps | ing-style + revoked/generation-bump⇒0 |
| remaining tenant_job worker activities | `run_fenced` Bar-2 | as ingest | per batch |
| derived_publication (52) | restricted_identity sweeper behind source-epoch / retire-by-source fence (`llm_derivatives`) | publication fenced by source epoch; per-tenant iteration | per-sweep positive/negative |
| platform_maintenance (17) | restricted_identity (platform login) for real writes; exempt-with-reason for housekeeping/OTel | append-only audit stays exempt; no tenant bypass | per batch |
| primitive (9) | exempt "repository primitive, protected by migrated callers" — ONLY when ALL callers migrated (deterministic caller map) | no false-exempt to shrink numbers | caller-status map (518a07) |
| customer_command (22) | joined via `run_joined` | write-guard R2-R5, authz-first (unauthorized⇒0) | positive/negative/replay |
| signal methods (mirror _compensate/_settle/_note, pipeline notify) | `external_effect_saga` commit-first exactly-once claim | claim distinct from DB write | per batch |

## B. RED GATES (come to me as a review packet BEFORE landing: commit+base, contract ref, changed boundary, test evidence, deltas)
1. **Finance foundation DDL (migration 0116)** — `bam_finance.*_v1` routines + finance owner role + grants. Gate = `finance-authority-contract.md` §1-§8 + 518a07's prepared checklist. Hard requirements: overspend lock = `FOR UPDATE` on the budget/account row (NOT the advisory lock); authority moved Python→SECURITY DEFINER; finance owner role, column-level grants, REVOKE PUBLIC; clock-recheck-after-mutation + opaque 28000; dedicated finance principal (browser COMMAND never writes finance). Second-eye: 518a07.
   - **Status 2026-12-14:** `reserve_v1`/`transition_v1` slice built + RED-reviewed and ACCEPTED (reviewer `769755`), per owner's 2026-12-14 develop/test-vs-activate clarification in `finance-authority-contract.md` §9. No Alembic migration 0116 file exists or is needed — `bam_finance` schema already exists from migration `0096`; the routines install via `tenancy.provisioning.install_finance_authority` (migrations own tables/columns only, per `0105`'s own convention). Zero EXECUTE grantees; no production caller; `submit`/`_conflict` (ledger) and `ingest`/`_quarantine` (metering) not started. Merged into `integration/local-20261211` 2026-12-15 (builder session, `62cbbc` unresponsive; 11/11 PG tests rerun against the target and passing, clean merge, no conflicts). Caller integration (a real `AdmissionGateway`) remains the separate, still-gated step.
   - **Follow-up, non-blocking (2026-12-15):** `ruff`/`black`/`mypy --strict` gaps in the merged code — 22 pre-existing E501 lines in `tenancy/provisioning.py` (unrelated functions, not `install_finance_authority`), and `test_finance_reserve_authority_postgres.py` isn't black-clean and has 13 `mypy --strict` errors (untyped psycopg connection helper, `Thread.start`/`join` misused as if they return a value). Test-only/unrelated-function drift in already-RED-accepted code, no security or correctness surface (reviewer `769755` confirmed). Pick up whenever free between bigger things.
2. **Any NEW SECURITY DEFINER routine / grant / EXECUTE / RLS** in: Temporal reconciler, erasure, legal-hold, audit-PII, recovery enforcement, private-data, external-store lineage.
3. **Any §10 deviation** from a category pattern, or a new authority boundary beyond `finance/recovery-fence/erasure-audit-pii/upload-webhook/symmetric-portal` contracts.
Governance batches (erasure/legal-hold/audit-PII/recovery) are mostly AMBER migrations of EXISTING writers to their posted contracts; only a NEW routine/grant there is RED.

## C. ESCALATE to owner (genuine architectural/security decisions only)
- A new authority boundary not covered by a posted contract. - A change to a security invariant.
- OPEN (non-blocking): distinct super-admin portal/client hardening (owner's call).
- General cross-entity legal-hold authority is dependency-blocked (no foundation) — flag if a foundation is proposed.

## D. VERIFICATION / EVIDENCE POLICY (evidence-based incremental, §3/§4)
- Reuse prior evidence when the shared infra is UNCHANGED (run_fenced, fenced_rerun, the job/finance routines, grants, RLS, migrations). Re-verify affected behavior when any of those CHANGE; never reuse stale evidence for changed security behavior.
- Per batch: `writer_inventory.py --check` delta + targeted PG (positive/negative/concurrency/replay) + SQLite compat where the models change (the `~`-check ddl_if lesson). Full consolidated gate at integration checkpoints + final acceptance only.
- Reprovision the disposable routing stack when migrations/routines/realm/fixtures change (hygiene: stack from the current baseline).

## E. EXECUTION ORDER (owner §8) — dependency-ready
1 ingest+tenant_job+system-start+reconciler → 2 finance (admission/reservations/ledger/metering/provider/terminal) → 3 derived_publication+private-data+external-store lineage → 4 erasure+legal-hold+audit-PII+recovery → 5 remaining customer_command/platform_maintenance/privileged_admin/primitive → 6 final consolidated acceptance. Codex frontend + live-browser acceptance run throughout, independent.

## F. STATE TRACKING (integration-status.md is the source of truth)
Columns: implemented | tested(builder) | independently-reviewed(RED) | consolidated(FF'd baseline) | runtime-verified(tester live). One migration head, accurate writers.json, current feature metadata. No full re-audits without a concrete invalidation reason.
