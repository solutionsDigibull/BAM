# IMPLEMENTATION-REGISTER (generated from register.json — edit the JSON)

Updated 2026-12-05 · branch `claude/integration-local` · head migration `0095_llm_admission_foundation`

## Decisions
- **OWN-1** User (owner of record) accepts the DB owner's 69-line root-commit guard in joined_commands.py, its two tests and central-authority-storage.md as the integration starting point, subject to real concurrency/transaction-boundary/security acceptance tests; defects may be corrected on evidence.
- **ARCH-1** Co-located PostgreSQL authority, fixed LOGIN tenant isolation, restrictive RLS, joined auth+business transactions, deferral of dedicated DB-cell placement (chain 0084_tenant_placements and tenancy/sessions.py excluded), unified customer /login, separate restricted internal Super-admin auth.
- **LIM-1** No purge, production activation, destructive migration, push/PR, live DB. Original worktrees untouched.
- **SPLIT-1** Peer session 9adc59 owns: principal_sessions.py/connection_budget.py physical-close fix, storage/source_catalog.py + tests + docs, and D10/D11/D12 in NEW modules on branch codex/local-governance-recovery (from eb7cc4fd), migrations from 0093 only by asking this register. Peer session 69a986 owns auth central/session models, GuardedStepUp, joined commands, 0085 and hosting; no dual runtime authority: user_sessions (0092) is the only runtime session path until a reviewed cutover.
- **DB-1** Accepted 9adc59 physical-close commit 57bc3012 (PhysicalCloseGuard), cherry-picked and wired into principal_pools.py. 0086 in this branch is an OLDER copy of 9adc59's source anchor (their frozen 71565ad1 has a 75-case proof); exact source diff required before claiming that evidence. Migration 0093 unclaimed. 9adc59 register is HISTORICAL_DESIGN_AND_EVIDENCE_SNAPSHOT_ONLY; this file is the live authority.
- **D11-1** Merged 9adc59 599c1145 (metering/resource_counters.py, 45 unit tests, docs). D11 remains PARTIAL: lifecycle/gauge/byte-seconds, exclusive hierarchy allocation/rollups, collectors/verifier/custody outstanding. Receipt/source enrollment must persist one canonical producer + counter sequence/reset lineage.
- **INBOX-1** Migration 0093_accounting_inbox allocated to 9adc59 (down 0092); 0094 unclaimed. Merged af8ede08 storage source catalogue.
- **D12-1** Merged 9adc59 8e6ee9c2: recovery/manifest.py offline preflight (22 tests). D12 remains PARTIAL: no capture/restore/release provider, no custody/fencing runtime.
- **INBOX-2** Merged 9adc59 6848e1c2 (0093_accounting_inbox, consumer_inbox package). Verified here on owned PG: fresh upgrade to head, alembic check clean, downgrade 0092 + re-upgrade, owner-only ACLs on both tables. Their 9 canonical PG cases (own fixture BAM_INBOX_TEST_DSN) were NOT run by me. Catalogue: consumer_receipts/consumer_conflicts owner-only authority. 0094 unclaimed.
- **AUTH-SEL-1** Selected authority for the M5/M6 cutover: the APPROVED central authority (issuer/principal/family + tenant/project/grants + admission/lease, R0-R9 lock order, joined command). user_sessions (0092) + write_guard R2-R5 is TRANSITIONAL and is retired in the single cutover; no dual-write. Merged 69a986 commits ca6b5eaa..e24c441c (enrollment, reauth, step-up, AuthenticationCommitOwner) cherry-picked, disabled and unwired; 214 tests incl. their PG enrollment/migration suites pass on the owned fixture.
- **AUTH-SEL-2** 69a986 accepted the single central authority and owns NEW identity/request_adapters.py (+tests) and will freeze ports. Cutover gates BEFORE HTTP enablement: (1) BFF/browser supplies a server-verified app lease UUID bound to issuer/sub/sid/client/local actor (no lease synthesised from bearer sid); (2) pooled Session adopted only after a same-root C0 held-proof callable(session, CustomerContext) tied to the root (info dict is not proof; no new session.begin/connection/RPC); (3) tenant COMMAND purpose alone does NOT authorise raw issuer/principal/family reads or critical auth DML: no raw critical-DML/global-table grants to make the ORM facade work; the trusted command SQL/definer boundary is still required; (4) request admission commits security only; JoinedCustomerCommand reacquires all guards on the later business root; ExternalRecoveryPermit acquired outside SQL.
- **AUTH-SEL-3** Merged 69a986 ad63ad89 (identity/request_adapters.py: prepare_customer_session ports admit/command/first_login/reauthenticate/step_up), disabled and unwired; 100 unit tests pass. HTTP cutover and retirement of 0092 remain BLOCKED on: (a) the reviewed trusted SQL execution/role boundary for critical auth DML and global issuer/principal/family reads (tenant COMMAND grants stay without them), (b) central principal/family registration and revoke writers, (c) server-owned verified app lease UUID from the BFF, (d) a pooled C0 held-proof callable, (e) shared SQL/C0 agreement. Owner of (a),(b),(d): 69a986 with 9adc59 (credential guard); owner of (c) and the HTTP adapter: this session, frozen only after (a)-(e).
- **C0-1** Merged 69a986 2b5b9df4 (db/auth_command_sql.py: bam_auth.assert_credential_v1, never auto-installed, no caller grants) + 428968c8 (PG qualification test). Author evidence: 11 actual PG pass on their fixture (12th retire-wait case prepared). Pooled C0 receipt (call C0 once before R0; cache exact Session+Connection+root/backend/xid/binding/expiry; invalidate on root end/reconnect) is MINE and NOT yet implemented.
- **C0-2** tenancy/credential_receipt.py: acquire_credential_receipt (runs bam_auth.assert_credential_v1 once on the active pooled root; verifies every returned field against the pool's trusted PrincipalBinding) + assert_credential_held (LOCAL: same root object, connection, driver handle, backend pid, root active, binding unexpired; no SQL/lock/RPC; context accepted, not trusted). Receipt dies with its root. 3 actual-PG tests + 12 of 69a986 on the owned fixture pass (15). The function is NOT installed in any runtime database and no EXECUTE is granted to any tenant principal; cutover remains blocked on the human/registration/revoke routines and the allowlist review.
- **FIN-1** Merged 9adc59 1c087f5a/4f8e72bc/a9f6eb1a: pure exposure math + 0094_financial_reservations (financial_budgets, financial_reservations, financial_budget_events), owner-only, DISABLED, legacy llm_budget_reservations/token caps untouched; single-admission cutover, terminal release verifier and finance roles remain open (D10 PARTIAL). Catalogue: 3 owner-only authority entries with no exposure (own entries, equivalent to their a7ad5529, not cherry-picked). Verified here on owned PG: upgrade to head, alembic check, downgrade 0093 + re-upgrade, owner-only ACLs. Their 41 PG cases (own fixture) not run by me; author claims 156 passed. Also merged 69a986 pool repair 0e5bb6ad+d4252ede (pool failure tests 17 unit).
- **FIN-2** Agreed 9adc59 single-admission cutover plan (docs/database/single-admission-cutover-plan.md): one backend per retained invocation, one admission per provider attempt, no FINANCIAL->legacy fallback, all-or-none account/producer coverage, lock order C0/R0->R1 account/budget->R2 tenant->R3 project->R4/R5->sources/audit in one root, financial roles/terminal verifier are real gates. Slices A,B,D (9adc59), C (69a986 outer boundary + 9adc59 inner), E worker caller edits (workers/llm/* and token-budget writers) = this session ONLY after A-D reviewed, F recovery. 0095 unclaimed.
- **FIN-3** Merged 9adc59 d51cfc29: llm_admission/policy_snapshot.py (pure, reuses BudgetCaps) + 0095 model plan (SEVEN relations incl admission_attempt_events). 0095_llm_admission_foundation allocated to 9adc59, not yet built. Merge check: 102 admission/policy tests pass.
- **FIN-4** Merged 9adc59 9a67f4ba: 0095_llm_admission_foundation (7 owner-only relations incl admission_attempt_events; TemporalRun gains scope_key anchor), disabled, no worker callers/grants. Verified here on owned PG: upgrade, alembic check, downgrade 0094 + re-upgrade, owner-only ACLs on all 7, lineage/catalogue tests (43 passed; their 30 PG cases need their own fixture, not run by me; author claims 120 passed). Slice A done (partial D10); B/D 9adc59, C 69a986, E (workers/llm callers) mine, still held.
- **FIN-5** Merged 9adc59 ca47b0f7 (slice B finance ports) and 23ad8748 (slice D workers/llm/admission_adapter.py, pure async adapter with fake gateway, unwired). Merge check: 84 unit tests, ruff/mypy clean. Slice E (my caller edits in workers/llm/{client,store,budget,meter,embed}.py) waits for: production gateway (C0/R0/R1 SQL via 69a986's outer boundary), 0096 receipt/terminal-state SQL, token-cap writer guards. Not started.
- **FIN-6** 0096_financial_terminal_resolution (down 0095) formally allocated to 9adc59 on plan 1c51add7 (six owner-only relations, RESOLVED retains claim identity, no deletion, complete invocation census under account UPDATE, bam_finance.apply_terminal_v1 with zero runtime grantees until the outer auth scope review). Merged plan + census ports (pure; 97 tests). No DDL yet.

## Upstream note
upstream/1431-df30-sow-verification-backend (unmerged branch) also uses 0084_sow_verification; renumber/merge before any publication. No local number is an upstream reservation.

## Milestones
| ID | Title | Status | Notes |
|---|---|---|---|
| M1 | Integration and repository checks | accepted_partial | one branch/one head; ruff/black/mypy/contracts green; unit+api+contract+temporal+security run on pre-M2 commit 4f7abc51: 13611 passed, 48 errors (fixed since), full rerun pending; PG sweep 324 passed/0 failed on that commit |
| M2 | Tenant/project integrity + D07 completion | runtime_exercised | composite tenant/project FKs for all 39 project tables + 44 parent refs; 0090 NOT VALID, 0091 validate; PG tests incl. refusal w/o repair; documented exceptions (audit_log, approvals, provisioning). Scalar FK removal deferred |
| M3 | Runtime fixed-login routing | security_enforced | principal-keyed bounded pools, shared budget, rotation fencing, lifecycle termination; RoutingMode off|shadow|on; ON verified through real app requests on restricted LOGINs | Worker routing: TenantScopeInterceptor sets the activity tenant (single consistent tenant_id in the activity input) -> JOB principal; mirror.sessions() routes when WorkerSettings.db_routing=on; tenantless access fails closed (4 unit tests, 131 related pass). NOT proven on PG/real Temporal worker. REMAINING: 9 platform jobs (idp_sync, notification outbox, connections rekey, derived/upload/llm sweeps, keycloak events) still use platform_scope and have NO session in ON mode (must iterate tenants or get a reviewed platform-job SQL surface); legacy 0079 GUC policy + tenant_guc.py removal needs a migration (0097 range). |
| M4 | Privilege exposure and RLS rollout | runtime_exercised | reviewed exposure specs per table+purpose, barriers (ENABLE+FORCE) installed, sbam_app stripped in disposable env; NOT done: replacing legacy 0079 GUC policy / removing tenant_guc (still present, off in ON mode), private-store routing for workers |
| M5 | Joined commands + all-writer lock retrofit | blocked_authority_gate | write_guard (approved Tenant>Project>User/grants>lease order, cursor-level DML enforcement, declared exclusive intent, late-expiry after flush) + 24 real-PG tests + 12 ON-mode API tests; wired for update_user/set_members. NOT done: global R0, joined central authority, closure over remaining ~40 writers, invitation/provisioning/SOW/ingest/masters declared intents, unknown-commit surface; final-recheck/post-wait clock fixes; PUT members/goal/revoke covered through ON-mode API on restricted LOGINs (13 API tests) | GATE BLOCKED: authority protocol (0092 lease + write_guard R2-R5) is NOT assumed equivalent to the approved central principal/family/current-grant joined R0-R9 contract, and the cursor DML guard is a guard-rail, not an SQL privilege boundary; one jointly reviewed protocol + owner-reviewed SQL command boundary required before M5/M6 can be accepted |
| M6 | Session enforcement + account lifecycle | blocked_authority_gate | server idle/absolute per role, human-activity only, logout-all, role/deactivation revoke, azp required, realm max 12h, approval key versions + attempt budget, limiter degradation. NOT done: Keycloak/Auth.js refresh-reuse coordination, break-glass, account lifecycle journeys, super-admin channel; lease hardening: signed auth_time required, exact binding, cumulative caps; mark_step_up removed (no ceremony proof). session_enforcement=auto is ON in deployed environments | GATE BLOCKED: authority protocol (0092 lease + write_guard R2-R5) is NOT assumed equivalent to the approved central principal/family/current-grant joined R0-R9 contract, and the cursor DML guard is a guard-rail, not an SQL privilege boundary; one jointly reviewed protocol + owner-reviewed SQL command boundary required before M5/M6 can be accepted |
| M7 | Private-object gateway + derived-data isolation | runtime_exercised | links bound to issuing account+session, session required, client proxies attach token. NOT done: derived-data lineage/deletion generation, private-owner object checks |
| M8 | Unified authentication UI | runtime_exercised_partial | neutral /login + legacy redirects + auto workspace continue + server-authoritative session-expiry warning with explicit Continue (reads never extend), 1253 client tests. NOT done: multi-tenant workspace picker (needs backend: a token with >1 tenant claim currently resolves to NO tenant; server-side membership listing + switch endpoint required), real browser/Keycloak journeys, invitation/recovery journeys, a11y audit |
| M9 | D08-D12 | planned |  |
| M10 | Expense, metering, pricing, finance roles | planned |  |
| M11 | Hardening, performance, integrated acceptance | planned |  |

## Commits

## Tests (never combine totals from different commits)
| Commit | Run | Result |
|---|---|---|
| `integration 4f7abc51` | server unit+api+contract+temporal+security | 13611 passed, 211 skipped, 48 errors (test fixture FK, fixed in later commit) |
| `integration 4f7abc51` | actual-PG sweep | 324 passed, 0 failed, 413 skipped (compose-stack/non-owned fixtures) |
| `m2 dde1ab5c` | client vitest/lint/format/typecheck Node 22 | 1245 passed, lint 0 errors |
| `integration 86323cab / m2 5ca6f714` | targeted PG: write_guard 24, routing ON API 12, session enforcement/locks, principal pools 7 | all passed |
| `eb7cc4fd` | full server `pytest tests` (owned PG fixtures, Node 22) | 13932 passed, 445 skipped, 1 xfailed, 35 failed. All 35 were test/fixture defects: module-level expired tokens and unauthenticated link fetches in download tests (A-04 change), rbac matrix lacking the 3 new session routes, 4 migration tests pinned to an old head. No product defect found. |
| `m2 at fixes (merged a8f30cb6)` | the 35 failures' files + rbac + PG migration tests | 1736 passed |
| `integration a8f30cb6` | client lint/format/typecheck/vitest/production build, Node 22 | lint 0 errors (76 warnings), prettier clean, typecheck clean, 1245 passed, build ok (includes /login and /login/continue) |
| `integration a8f30cb6` | full server regression rerun | 14094 passed, 445 skipped, 1 xfailed, 0 failed, 0 errors (43 min, owned PG fixtures, Node 22). Skips: compose-stack/Keycloak/docker-dependent and fixtures not owned here |
| `9adc59 96ba308c (merged here as 4e72d26d)` | consumer inbox: 51 unit/SQLite + 10 actual PG on 9adc59's own fixture (author evidence) | 61 passed, 0 skipped/errors; canonical 0093 upgrade/check/empty roundtrip, nonempty downgrade and busy/default-ACL refusals, owner-only ACL, pending-commit abort, unique-winner/replay, immutable facts, nested business rollback. Not production grants, real authority, financial consumers or full make check. |
| `m2 (merged) 428968c8+` | my owned PG: pool 9, creator faults 2, write guard 26, session locks 3, scope lineage 7; ON-mode API 13 | 47 passed; 13 passed |
| `integration (this merge)` | C0 credential PG 12 + receipt PG 3 on my owned fixture (container released) | 15 passed |
| `integration be3b7ff1 (m2 9fd10f20)` | C0 receipt contract: 6 unit + 4 receipt PG + 12 C0 PG on my owned fixture | 22 passed = 6 unit + 16 actual PG (not 22 actual PG). 69a986 independently rechecked the delta with mock probes only (no PG rerun). |
| `9adc59 5c7d2f36 (merged here as ed38d8e5)` | expense->inbox adapter: 71 unit/SQLite + 16 actual PG on 9adc59's fixture (author evidence) | 87 passed, 0 skips/fail/errors; real ledger->retained source->inbox replay, corroborating raw + transport retry, correction, signed credit, rollback, callback-commit refusal. Owner-only/synthetic scope verifier; no financial runtime grants, provider truth, billing or wallet. My merge check: 40 unit passed, 16 PG skipped (not run by me). |

## Defects
- A-01: fixed
- A-03: fixed-in-merge
- A-11: fixed (renumbered, placement dropped)
- A-02: partly (routing ON proven; legacy default still off)
- A-09: fixed (documented exceptions)
- A-10: open
- A-04: fixed (gateway)
- A-05: fixed (server enforcement)
- A-06: code_written
- A-12: partly
- A-13: open
- A-14: fixed
- A-16: open
- A-17: fixed
- A-18: fixed
- A-19: fixed (D07 committed)
- A-20: node22 at /home/Fool/bam-hosting-tools/node22
- A-07: fixed
- A-08: fixed (budget primitive; not yet wired into callers)
- A-21: open
- A-22: open
- principal_pools-close: fixed (checked physical close, retained leases, uncertain counted); pooled-runtime acceptance pending
- prepared-stmt: fixed (prepare_threshold=None)
- G-1: open: DML hook is guard-rail not security boundary; owner-reviewed SQL command boundary still required before claiming critical-DML denial
- G-2: open: M5/M6 authority + actual-role critical-DML gates BLOCKED pending joint protocol with 69a986
- pool-creator: fixed; PG rerun done: pool PG 9 + ON API 13 pass
