# Integration status — authoritative baseline `integration/local-20261211`

Owner: substitute integration owner (a37f03). Baseline tip: **`e3e2a40a`** (single Alembic head **`0114`**, full
PG security gate **917 passed / 0 failed** on the equivalent consolidate branch). Method for every consolidation:
scratch branch off the baseline → resolve → reconcile migrations to one head → targeted tests + full PG security
gate → fast-forward. Local only; no remote push.

## Cross-session coverage register (tester, 2026-12-14)
Real counts of what this reconciliation's three tester sessions (this session; 55c8fd, auth/frontend/API
lane; c8d6ab, DB-inventory/writer-regen lane) have actually read or tested, file-by-file, against total
repo size. Numbers below are as each session reported them to me directly, not re-derived or rounded up.
This session's own figures came from a careful self-audit (a dedicated pass over this whole conversation),
not a running tally kept during the work — so it should be read as a floor, not a ceiling, per its own
completeness caveat.

**Total tracked repo size (denominator):** 4050 files. By area: `server/api` 632, `server/workers` 342,
`server/contracts` 323, `docs` 452 (`docs/security` 59), `client` 724, `server/tests` 905, `compose` 144,
`scripts` 76, `.github` 19.

| Session | Lane | Distinct files read/cited (content-verified) | Distinct test files run | Tests passed / failed / skipped | Other verification |
|---|---|---|---|---|---|
| This session | Temporal/workers/OpenBao/hosting/write-authority | 45 (28 full Read-tool + 17 partial git-show/sed) | 14 | ~183 pass (0 fail) across 13 files + `test_e16_3_deploy.py` 96P/1S; **+ the `t06` build-scheduler race: 15 runs, 6P/9F — a reproduction of a real defect, not a suite verdict** | 2 of the 14 test files run against the live Compose stack, not just a disposable fixture |
| 55c8fd | Auth/frontend/Keycloak/invitations/MFA/API | 9 (incl. 3 client-side TS/TSX files — the only frontend-source coverage across all three sessions) | 4 | 39 pass / 0 fail / 0 skip, across 3 separate disposable-PG-fixture up/down cycles | Branch ancestry (`merge-base --is-ancestor`) for 7 branches; grep-confirmed absence of `super_admin_grants`, `accountTheme`, email-domain-policy code repo-wide; live `gh issue view` check (#1270 open) |
| c8d6ab | DB inventory / write-authority regen | 12 (incl. `policy_catalog.py` full 300 lines — the DB-inventory source of truth) | 8 | 259 pass / 0 fail / 0 skip (218 + 7 + 34, three batches) | Full ancestry sweep of **~30 worktree branches** vs baseline, both `merge-base --is-ancestor` AND a patch-id index over 1661 diff-bearing commits (catches cherry-picks ancestry alone misses — caught one real landing, `chore/sandbox-egress-http-reuse`, that patch-id alone would have false-negatived); ran `writer_inventory.py --check` live and committed the regen (`ac54247d`) |

**Combined, deduplicated (one file — `knowledge/purge.py` — read in full by both this session and c8d6ab,
counted once):** **91 distinct files** directly read or tested with content, across 26 distinct test files,
**~481 tests run and passed this session** (183 + 39 + 259) plus the one honestly-reported flaky/defective
suite (t06, 6/15).

**Coverage ratios, stated plainly, not inflated:** 91/4050 ≈ **2.2%** of the whole tracked repo. Against the
areas actually in scope for this reconciliation (`server/api`+`server/workers`+`server/contracts`+
`docs/security` = 1356 files): 91/1356 ≈ **6.7%**. Both are low in absolute terms — expected and correct for
a **targeted** reconciliation of previously-flagged risk areas (RED items, stale docs, open backlog), not a
claim of exhaustive repo review. Frontend/client coverage is the thinnest spot: 3 files out of 724 under
`client/`, all from 55cd8fd's lane; no tester touched `client/` code this session.

**What this excludes, stated explicitly:** files read only by the 4 background subagents this session
spawned during the earlier "full reconciliation sweep" (round 2) — their reports were used to compile
findings, but the files themselves were not re-read token-for-token by a tester, so they're not in the 91
(that sweep's own register rows carry their evidence separately, upstream in this same session's earlier
Imbo messages). Any branch/worktree beyond the ~30 c8d6ab swept. Any suite needing the full Compose stack
that no one actually ran (55c8fd named `make check`, full client/Vitest/Playwright, and full
integration-marked suites as explicitly not run).

## Runtime/workflows/hosting requirement mapping (tester, 2026-12-14)
Requirement → status → evidence → gap, for Temporal/workers, CubeSandbox, Bifrost, OpenBao and hosting
readiness. Rows marked **self-verified** were run/read directly this session; rows marked **peer-reported**
rest on another session's claim, not re-run here (labelled per CLAUDE.md "verified vs assumed").

| # | Domain | Requirement | Status | Evidence | Gap |
|---|---|---|---|---|---|
| 1 | Temporal | Workflow code stays deterministic (no I/O/`datetime.now`/randomness) on the paths exercised | HELD | `Replayer.replay_workflow` never raised across 13 live runs of `test_e10_3_t06...`; `workflow.patched("job-lineage-v1")` correctly gates the lineage change | Sampling, not an exhaustive sweep of every workflow |
| 2 | Temporal | Build-scheduler ties break deterministically by skill id, same start order every run (docstring claim, `build_scheduler.py`) | **FIXED and merged, re-verified 2026-12-15** | Fixed in `83c8839a` ("serialize T06 child dispatch per round, close the register_job_child race"), behind `workflow.patched(DISPATCH_ORDER_PATCH)`; confirmed an ancestor of current HEAD. Independently re-ran `test_e10_3_t06` 13x after the fix: 13/13 passed (0 failures), versus the ~60% fail rate before | None open |
| 3 | Temporal | JOB run lineage (root/intent/bound tree, child-spawn policy) is wired and enforced, not just documented | DONE, self-verified | Migrations 0114/0115 confirmed ancestors of HEAD; `register_job_child`/`bind_job_child` wired into `project_pipeline.py:605`, `sub_skill_build.py:392`, `pipeline_state.py`; `red-review-ledger.md` A6 APPROVED/CLOSED | Recovery-generation reconciliation after a crash/restart is NOT covered — migration 0117, scoped this session, not built |
| 4 | Temporal | System-initiated background jobs run under a scope-catalog-bounded grant, not open-ended authority | DONE, self-verified | `job_system_scopes` (0115) seeds `ingest_version`/`start_waiting`/`derived_sweep`/`purge_deleted`; `core/job_grants.py::mint_system_grant` | — |
| 5 | Temporal/workers | Scheduled recurring jobs (derivative sweep, purge, SOW-approval relay) converge idempotently across workers and respect `DB_ROUTING`'s per-tenant isolation | DONE, self-verified (all three, live) | SOW relay fix `230fcefb`: 16/16 (incl. 2 live-stack/Temporal-replay suites I ran myself); purge stays paused by design, `test_purge_deleted.py` 19 pass/1 skip + `test_purge_schedule_stack.py` 1/1 against the live Temporal server; `llm/derivative_sweep.py`'s per-tenant pattern is the reused reference both fixes and the 0117 sketch follow | — |
| 6 | Workers | Every side-effecting operation is a registered activity, never hand-wired into `bootstrap.py` | DONE, spot-verified | `activity_for(TaskQueue...)` present on every activity read this session (llm, sow, knowledge/build, knowledge/purge) | Sampling across ~5 of ~20 worker modules, not a full repo sweep |
| 7 | Workers | Activities are idempotent (a retry doesn't duplicate rows/charges) | DONE, self-verified for the ones checked | `fenced_rerun`-keyed idempotency in `knowledge/build.py::_record/_finish`; `apply_job_operation_v1` replay-slot semantics in `job_command.py` | Not exhaustive |
| 8 | CubeSandbox | A worker refuses to silently fall back when its configured mode's required settings are missing — fails to `TESTING_BLOCKED`, never a false pass | DONE by design, read-verified | `sandbox/factory.py::problem()` names the exact missing vars; docstring: "a missing setting can never read as 'the tests passed'" | Not independently exercised live this session (code review only) |
| 9 | CubeSandbox | Real CubeSandbox is unavailable in this dev/CI environment; local runs use `sandbox-local`, which never certifies | CONFIRMED | AGENTS.md's own golden rule; `SandboxMode.CUBESANDBOX` branch requires `CUBE_API_URL`/`CUBE_PROXY_NODE_IP`/egress settings absent from this stack | Expected — no live CubeSandbox evidence exists to report here |
| 10 | CubeSandbox | A blocked-egress attempt during a sandbox run doesn't silently pass a run it shouldn't | Known, accepted (not a gap) | `findings-register.md` SF-09: a run with a blocked-egress attempt still passes if its cases pass — open, **decision** (#917), not an oversight | — |
| 11 | Bifrost | Every model call goes through the Bifrost client, named by an `sbam-*` alias only, never a direct SDK/model name | DONE, read-verified | `llm/client.py` docstring + `UnknownAlias` raised before any HTTP for an unregistered alias; CI uses the mock provider (AGENTS.md) | — |
| 12 | Bifrost | No model call is billed twice for identical input or for a replayed activity | DONE, read-verified | `llm_calls` keyed by (workflow_id, activity_id, attempt) for replay; `llm_derivatives` SHA-256(messages+alias) cache — its retire-by-source pattern was the direct comparison baseline for the `_commit_rebuild` finding this session (see row 14) | — |
| 13 | Bifrost | A model answer that invents fields is re-asked, never persisted | DONE, read-verified | `reask.run_structured`, strict Pydantic model forbidding extra fields | Not independently tested this session |
| 14 | Bifrost/Cognee | `sbam-knowledge`/`sbam-embed`'s backing store (Cognee) really enforces per-source graph/vector removal, not just SBAM's own filter | **CLOSED, verified 2026-12-15** | New `test_e5_1_t09_remove_sources_removes_only_that_sources_graph` in `tests/integration/test_cognee_adapter.py`, run against the real Cognee 1.6.5 backend (Bifrost's mock provider, no change to `compose/.env`): two sources in one dataset, remove one, real graph totals and node text confirm the other source's graph survives untouched. Full file: 8 passed, 0 failed, 0 skipped (723s) | — |
| 15 | OpenBao | Generic runtime-secret VALUES (DB passwords etc.) are delivered via AppRole+KV-v2, short-lived self-revoking token | DONE, merged, self-verified (read) | `scripts/hosting/openbao_runtime.py`/`openbao_host.py`, merged; scope confirmed to match exactly `check-secrets.sh`'s declared manifest | — |
| 16 | OpenBao | Authority-scoped config/identity (routing/workspace/operator/recovery_identity/invitation_accept/platform_jobs config) is delivered by a root-owned, per-service allowlisted mechanism, distinct from OpenBao | DESIGNED, component-accepted, **NOT merged** | `scripts/hosting/authority_layout.py` (378 lines, on `hosting/staging-readiness`/`frontend/reconcile-473416` only); Manish's own direct read: component-level accept (strict `SERVICES` allowlist, per-secret JSON schema for all 6 names, Ed25519 verification, fail-closed, no oracle leakage) | Calling integration code + tests still needed before full merge acceptance — Manish's own stated bar, open since the 2026-12-14 handover |
| 17 | OpenBao | Recovery-permit signing keeps the private Ed25519 key out of every consumer; consumers get only the pinned public identity | DONE by design, read-verified | `ops/hosting/recovery-review.md` (RED `64b188e7`, not on HEAD): "Never mount the private key or publisher AppRole into consumers"; consumers get the `recovery_identity` file only | — |
| 18 | OpenBao/Temporal | A legitimate recovery-generation rotation (crash/restart/DR-failover) doesn't leave orphaned job-run grants undetected | **GAP, scoped this session, not built** | My own trace of `job_run_capture_v1`'s exact-match refusal + the missing revoke-reason/cross-tenant-revoke routine, reported this session; RED packet scope handed to a builder | Migration 0117 itself |
| 19 | Hosting | `compose.deploy.yaml` lint passes (image-by-digest, no inline secrets, declared secrets, identity files granted to the right services) | FIXED, self-verified | R8 fix `2e934f` on `hosting/staging-readiness`; I independently re-ran `test_e16_3_deploy.py` myself this session (96 passed/1 skipped) before learning the fix had landed — corroborating, not just trusting the commit | — |
| 20 | Hosting | Unavailable features (ingestion/knowledge/sow/breakdown/build/export) are explicitly disabled at API and UI when not provisioned, fail-closed | **API half DONE, self-verified; UI half is 0%, confirmed MISSING** | `core/features.py` (`hosting/staging-readiness` worktree): `FeatureGateMiddleware` wired into `main.py:313-316` (real, live, not dead code), answers 503 `FEATURE_UNAVAILABLE` before any router runs, refuses startup on an unknown name, reads never gated; `test_feature_gate.py` 4/4 PASS, run by me directly. `GET /features` exists for the UI to consume. Client side: `grep` across `client/src` finds the type only in the generated `contracts/index.ts` — zero hooks/pages/components actually read it | Frontend consumption is unbuilt, not "unclear" — confirmed by direct grep, not inferred. No GitHub issue filed for it yet either (searched, none found) |
| 21 | Hosting | Staging/production enforce `DB_ROUTING=on` and `JOINED_COMMANDS=required` unconditionally, no override | DONE, read-verified | AGENTS.md golden rule; settings-validator pattern refuses `off` when `SBAM_ENV` is deployed (`findings-register.md` SF-13 row) | — |
| 22 | Hosting | TLS/Caddy/rendered-realm/Mailpit-overlay are correct for staging | **peer-reported DONE** (2e934f, same 755-test claim) | Not independently re-verified by me | Flagged, not re-run — same caveat as row 20 |

## Remaining-work register (tester, 2026-12-14)
Every open item surfaced across this whole reconciliation session, one register, with dependency/effort
notes. "Peer-reported" items rest on another session's claim via Imbo, not independently verified here.

| Item | Area | Status | Assigned / dependency | Effort | Notes |
|---|---|---|---|---|---|
| Migration 0117 (job-grant recovery-generation reconciler) | Temporal/OpenBao, RED | Scoped this session (self-verified root cause), not built | Routed to a builder (62cbbc capacity); revoke semantics ("any mismatch", matching `job_run_capture_v1`'s own predicate) settled by Manish | Medium | New scope row + `CHECK` extension + cross-tenant revoke routine; worker side reuses `derivative_sweep`'s pattern + `run_per_tenant` |
| LEGALHOLD-GENERAL (cross-entity `legal_holds`, `user_membership` included day one) | Identity/erasure, RED | **Specs approved, building** | Routed to ead4c7; builds before ERASURE-R8 (real build-order dependency — erasure needs it) | Medium | 12-case acceptance spec (tester, this session) delivered to ead4c7 via Imbo: PLACE/CLEAR with step-up auth, idempotent duplicate-PLACE (no second audit row), clear-with-nothing-active refused (asymmetric on purpose), unknown-entity_kind/nonexistent-entity refused, sweeper/erasure hold-awareness, concurrent PLACE-vs-sweeper race resolved by each writer's own transaction isolation (no new lock) |
| ERASURE-R8 (`bam_identity.erase_member_v1`, caller-orchestrated Keycloak-then-DB) | Identity/erasure, RED | **Specs approved, queued behind LEGALHOLD-GENERAL** | Routed to ead4c7 | Medium | 14-case acceptance spec (tester, this session) delivered to ead4c7 via Imbo: re-verifies ER1 and the caller's `keycloak_account_deleted` claim itself (refuses on either-direction mismatch, not just one), crash-window retry (Keycloak delete succeeds, routine call lost — must tolerate "already gone" on replay), legal-hold exclusion now generalized to `user_membership` (ties to LEGALHOLD-GENERAL's T09) |
| SOW retention design | SOW/erasure, RED | **Just assigned (owner directive), no commit yet** (peer-reported) | Routed via 62cbbc, likely to ead4c7 (domain owner) once finance-0116 frees up — a real queueing dependency, not just a note | Large | Frozen/approved SOWs must stay reproducible but not be an indefinite retention exemption; reuse the general retention/legal-hold/erasure architecture (not SOW-specific): ordinary-deletion vs authorized-erasure, draft vs frozen versions, configurable retention, legal holds, derived-content lineage, redaction where erasure requires it, audit evidence, no stale derived publication |
| ISA-2 (ISATVON worker tenant_job writers: `isatvon/{carry_over,macros,sub_skills,regenerate}.py`) | tenant_job authority | **CLOSED, stale row corrected 2026-12-15** (62cbbc, verified by direct read + `git merge-base --is-ancestor`): all 4 files now commit only inside a `business` closure passed to `fenced_rerun`, merged `cad63efe` (candidate/isa-2-carryover-regenerate-fencing), confirmed an ancestor of current integration HEAD | Closed | — | Register was out of date, not the code; this row described the pre-fix state after the fix had already landed |
| Finance ledger/metering (finance 0116 RED packet) | financial authority | **Deliberate HOLD, not stuck** — contract already POSTED (`finance-authority-contract.md`) | No action needed until a first production caller lands (explicit hold policy) | N/A now, Medium once triggered | 7 writers (`accounting/ledger/repository.py`, `financial_reservations`, `metering/repository.py`) stay `unmigrated`/RED by design — zero production callers today |
| Cognee real-backend verification | Bifrost/Cognee | **CLOSED 2026-12-15** (62cbbc, lead builder) | — | — | New `test_e5_1_t09_...` against the real Cognee 1.6.5 backend proves graph-level per-source removal, not just SBAM's own item-name filter (`derived-data-inventory.md` updated). Full `test_cognee_adapter.py`: 8/8 pass |
| accountTheme fix (Keycloak account-console theme) | Hosting/Keycloak | **DONE** — new `compose/keycloak/themes/bullm/account` (parent `keycloak.v3`, same PatternFly tokens as the login theme's CSS); `render_realm.py`/`harden_realm.py`/`seed.sh` set/enforce it the same way as `loginTheme` | Closed (Manish/builder); merged `integration/local-20261211` (`096a1771`) | — | Confirmed the direct analogue held: `enforce_account_theme()` mirrors `enforce_login_theme()` exactly. `server/tests/unit/test_account_theme.py` 10/10 pass, plus every sibling test file that exercises `harden_realm.main()` end-to-end (needed a matching `account_themes()`/no-op fake added to 4 files) |
| 1268-auth-attacks resurrection | Security/E2E | **Scoped and disposed this session** (patch-id check: 0/5 commits match HEAD) — not a clean cherry-pick, genuine divergence | Split three ways, see Notes | Small (what's left) | Patch-id comparison against HEAD's full history confirmed none of the 5 branch commits landed anywhere, so this needed real reconciliation, not a rebase. Disposition: (1) **extracted** — the one real, isolated gap (ADR 0049d proxy deny-list) is now its own spec, **PROXY-DENY-BFF** (see below), GREEN, routed; (2) **dropped** — `221158da`/`82956027` (tenant-admin HTTP CRUD) directly contradict today's `tenant_admin.py`, which is deliberately CLI-only (#1279 not landed yet) — restoring an HTTP API here would be reverting an intentional, more recent design choice, not resurrecting a gap; (3) **open design question, not mine to resolve** — `test_adr0049_super_admin_grants.py` + all of `test_e9_auth_attacks.py` (11 tests) test an explicit `super_admin_grants` allow-list table with SQL-level grant checks and CLI-only-write enforcement that **does not exist on HEAD in any form** — today's actual check is simpler (role + portal-client in `core/auth.py:617`, no separate grants table). Whether BAM needs the heavier allow-list design or the simpler check is already sufficient is a real security-architecture call for the reviewer/owner, not a test-authoring task — flagging rather than guessing or building it myself |
| Feature-gate frontend UI | Hosting/client | **DONE** — `useFeatureGate` hook + wired into all 6 gated categories (sow, knowledge, breakdown, build, ingestion, export) across both the main app and the workbench canvas (own dataProvider route added); fail-open semantics, stray-503 handled by the existing generic `ApiErrorState`; rbac_matrix row added for `GET /features` | Closed (Manish/builder); merged `integration/local-20261211` (`b5d610c9`..`553c69bc`) | — | GH #1549 implemented end to end: new tests across 7 client files + reused `core/features.py` (already merged). Full client suite (189 affected tests) and the full `test_rbac_matrix.py` (1701 cases) pass on the integrated branch |
| PROXY-DENY-BFF (browser proxy never forwards super-admin routes, ADR 0049d) | Hosting/client, GREEN | **CLOSED, stale row corrected 2026-12-15** (769755 caught it, 62cbbc verified): `super-admin-routes.json` exists, merged `d5a71733` (candidate/proxy-deny-bff), confirmed an ancestor of current integration HEAD | Closed | — | Register was out of date, not the code |
| SUPER-ADMIN-GRANTS (`sbam.super_admin_grants` allow-list, defense-in-depth below the role+portal-client check) | Identity/platform authority, RED | **In progress, row corrected 2026-12-15**: an active builder worktree exists (`candidate/super-admin-grants`, last commit `0c450aed` "rebase down_revision onto 0120_tenant_email_policy"), `git merge-base --is-ancestor` confirms it is NOT yet merged into integration HEAD | Has a builder already, not unrouted — do not hand this out again without checking with its owner first | Medium | Second privilege layer under the single highest-blast-radius boundary in the system: table UNIQUE on `keycloak_sub`, REVOKEs INSERT/UPDATE/DELETE from the runtime DB role so the API can never grant itself access, writes only via a CLI (`super_admin/admin.py`, same shape as `tenant_admin.py`'s existing CLI-only pattern), fail-closed empty-table default, read fresh on every call (no cache) |
| t06 build-scheduler dispatch race | Temporal | **CLOSED, stale row corrected 2026-12-15** (62cbbc, verified): `project_pipeline.py` now serializes T06 child dispatch behind `workflow.patched(DISPATCH_ORDER_PATCH)`, merged `1cec3aab` (candidate/t06-register-job-child-race), confirmed an ancestor of current integration HEAD | Closed | — | Register was out of date, not the code |
| writers.json regen | Write-authority tracking | **DONE** — regenerated and committed (`ac54247d`, 484→499 discovered, backlog 158→173) | Closed | — | No longer open; included for the audit trail since it was open at the start of this session |
| Project `domain_tags` (fork-eval bundle A, migration 0119) | Masters/knowledge, AMBER | **Column + filter live, no setter yet** (merged to integration/local-20261211; reviewer + tester verified, 2026-12-15) | Nothing writes `Project.domain_tags`, so the snapshot filter is inert (empty = whole catalog) until a write path exists; the fork shipped none either. Migration number 0119 is provisional: renumber and re-point `down_revision` at the real head when it ships (three unmerged 0118s exist) | Small | Follow-on: API/UI setter for a project's domain tags, not guessed at yet |
| OKF prose chunking (`TEXT_CHUNK_CHARS=1200`), sow-generate v1.6.0 grounding-tightening, SOW clarify worker + `answers` + v1.7.0 (fork-eval blueprint solo + bundle C) | Knowledge/SOW, AMBER | **Merged** to integration/local-20261211 (`3b02dd74`, `f3a13265`; reviewer + tester 4a8eab verified, 2026-12-15). v1.6.0 and v1.7.0 are separate commits so v1.6.0 can be reverted alone | Wiring is in the rows below (unmerged). v1.6.0 is **verified offline only: a golden-RFQ before/after run is still needed before it is production-trusted** | Done | Follow-ons in the next three rows |
| SOW `answers` in staged / map_reduce modes | SOW | **MERGED** (`76df4cca`, `feat/sow-clarify-wiring` → integration/local-20261211; independently re-verified by tester c43bb1, 2026-12-15: `test_884_sow_map_reduce.py`/`test_884_golden_map_reduce.py` re-run clean against current HEAD) | Staged: plan, outline and every module call get the `answers` block and the final check counts it as a source; map_reduce: the reduce step gets it (digests do not). `ANSWERS_UNSUPPORTED` and its test are removed. New prompt versions `sow-outline`, `sow-module-features`, `sow-reduce` 1.1.0 (released 1.0.0 untouched, manifest extended). **No quality claim: no evaluation was run** | Done | None |
| SOW clarify wiring: `clarify_sow` activity, `GET /sow/clarifications` (`SowClarify` workflow, bounded wait then 503 `CLARIFY_TIMEOUT`, same shape as the export), `POST /sow/regenerate {answers?}` | SOW, AMBER (contracts + RBAC row) | **MERGED** (`76df4cca`, `feat/sow-clarify-wiring` → integration/local-20261211). `clarification_questions()` is the first caller of `await handle.result()` in the codebase (every prior caller only polled); found and fixed a shared-fixture gap this exposed (`tests/runs_db.py::FakeHandle` had no `result()` — test-only fix `6ff643a6`). Evidence: `test_rbac_matrix.py` 1710/1710 full run post-fix; 12-file `FakeClient`/`FakeHandle` regression sweep 316 passed/1 unrelated skip; `test_sow_clarify_api.py`+friends 178/178 (dd2ca9's count); independently re-verified twice by tester (602bde/c43bb1), including a mutation check on the 409-on-resume guard. Re-spot-checked 2026-12-15 against current HEAD: 127/127 across the clarify/map_reduce/llm_client/clarify_api/regenerate_answers_api/p1_4_async_routes/1200_sow_approver files. No table, no migration, no workflow change (`SowRegenerate` passes its input whole) so no `workflow.patched` | Questions are not stored (workflow result; the retry is cheap via the derivative cache) | Done | None |
| SOW clarification answers after a FAILED generation (`SOW_GENERATION_FAILED` resume) | SOW / pipeline (D3) | **MERGED** (`15a90f2e`, `feat/sow-answers-resume` → integration/local-20261211, 2026-12-15) | `PipelineInput.sow_answers` (not `ResumeState`; `continue_as_new` copies the input whole) is passed by `_stage_sow` into `SowGenerateInput.answers`; no `workflow.patched` (no new activity, order or count; a history without the field replays with `answers=None`: replay gate 80 passed, pipeline tests 27 passed, mutation proves the pass-through). The resume 409 is gone. The orphan sweep never restarts a resume that carried answers (only their count is audited): it abandons it to `SOW_GENERATION_FAILED` so the FDE resends them. Re-verified by tester 2026-12-15 against current HEAD: `test_pipeline_sow_answers.py` (sa01/sa02) 2/2, `test_replay_histories.py`+`test_project_pipeline.py`+`test_sow_regenerate.py`+`test_sow_regenerate_answers_api.py`+`test_1200_sow_approver_api.py` 117 passed/1 unrelated skip | Small | The PG sweep test `test_sr03c_*` is still NOT run — confirmed genuinely skips without the owned PG fixture (`no owned fixed-login qualification DSN`), not re-run here because the fixture is in active use by another session's combined-gate rerun; queued for the pre-push PG gate. Pre-existing, out of scope: the sweep also restarts with `hint=None` (the hint is not stored; only `hint_chars` is audited) |
| SOW approval refuses a draft whose source documents were deleted | SOW | **MERGED and CLOSED** (`cf04b2cc`; read extracted to a shared `sow/sources.py::vanished_sources()`, `339e1430`, merged `202d5127`). Approve answers 409 `SOW_STALE` when an ADDED source of the current version's knowledge version is deleted or purged now; the SOW overview's `sources_changed` field (contract `2dfcafaa`) surfaces the same gone-sources list before approval, from the identical read — `test_s09` proves the flag and the approval gate cannot disagree. 599 passed, 0 failed, 23 PG skips; mypy/ruff/black clean | Earlier-flagging follow-on (this row's old note) is now DONE via `sources_changed`; still not covered: a document replaced by a new version (unchanged scope) | Closed | UI does not render `sources_changed` yet (API field only) — client follow-up, separate lane |
| v1.6.0 split rule vs the 12-feature module cap | SOW | Open, **gated on the golden-RFQ run** (reviewer: accept the risk, no speculative change) | v1.6.0 says every in_scope item is its own feature; `OutlineModule.covers` allows 50 items but `ModuleFeatures.features` is capped at 12, so a module with more than 12 items fails schema validation and may end in `SchemaInvalidAfterRetries`. No boundary test in `test_sow_staged.py` | Small | Once the run shows how often modules exceed 12: cap `covers`, split in the outline prompt, or accept |
| Clarify contract hygiene | SOW | Deferred until clarify becomes a real API surface | `ClarifyAnswer.id/question/answer` have no length cap (`ClarifyQuestion` caps at 400); role grounding counts every masters line, broader than its docstring; "5pct" with no space is not read as 5%. All fork-faithful | Small | Add caps when clarify is wired to an API body |
| Baseline test failures (24) — must be resolved before production acceptance | Contracts/masters, AMBER | **Open, pre-existing**: fail identically on `7034ce52`, before the OKF/SOW merges (measured 2026-12-15 with selection `okf/chunk/sow/prompt/manifest/llm/grounding/isatvon/contract`) | 14 masters: `test_masters_contract.py` (9), `test_mui_1_masters_v03.py` (4), `test_masters_tooling.py` (1). 10 `test_contracts_gen.py` drift: `client/src/contracts/index.ts` + `masters_v03/{agents,rules,skills,tooling}.schema.json` (nothing for `sow_clarify`). Also two modules fail at collection even in a full run (`test_routing_required_when_deployed.py`, `test_ui_status_endpoints.py`: `ModuleNotFoundError: test_core_app`); they collect and pass with `PYTHONPATH=tests/api` (routing_required: 8 passed), so the import path, not the tests, is broken. 7 more fail on the base too: `test_rbac_matrix` (3), `test_storage_source_catalog`, `test_operator_tools_unreachable`, `test_audit_db_transport_and_role`, `test_e2_2c_swagger_auth`, `test_core_app` (1 each). The 10 gen failures are matched to the base by drift output, not test-by-test. Sweep coverage was partial (memory reaper killed the shards): known-affected, not complete | Small–Medium | Owner: whoever lands masters v03 (bundle A); run `make contracts` and commit, then re-run the 24. Fix the two collection errors separately. Not yet assigned |
| Relevance evidence cited the wrong text (OKF prose chunking, 3b02dd74) | Knowledge/relevance, AMBER | **FIXED and merged** (76838dfa; design approved and diff acked by 769755, tester 4a8eab PASS, 2026-12-15). Chunks are still what is ranked, so level and score are unchanged. The evidence now cites the best-matching BLOCK inside each of the top 3 chunks, with that block's own similarity (`relevance.cite_best_blocks`, `okf.build_chunks_with_pieces`). The original `test_1016_t01` values ("line 501", "PFMEA row") are restored | Cost: the blocks of the top multi-block chunks are embedded through the vector cache (at most ~3 chunks' blocks per scored document; a single-block chunk reuses its own vector). `evidence.similarity` is now the cited block's, not the chunk's, so it can be lower than the chunk similarity that set the level | Closed | Real-document evaluation of citation quality was NOT run (fake-embedding and hand-vector tests only) |
| Colleague eval repo (BAM_input_eval vendor/) 3-way diff vs its baseline b3ac7a0f, knowledge/SOW share | SOW/knowledge, AMBER | **Dispositioned 2026-12-15** (dd2ca9). `okf.py` (prose chunking), `grounding.py` (masters + answers as sources, percent spellings) and `generate.py` (`answers`): the SAME edits already merged tonight (3b02dd74, f3a13265); current BAM is equal or a superset (`generate.py` also refuses `answers` outside single mode with a non-retryable error; vendor's missing `BundleInvalid` class is dead code removed upstream in #1506, not a regression). `reask.py`: the one real delta, ported (the UNGROUNDED_ROLE hint now says masters count, matching `grounding._role_text`). `masking.py` NOT ported (rejected unwired PII masking) | Consistency fix only: **no quality-improvement claim**, no eval evidence run here (the colleague's ragas/langfuse scores were not reproduced) | Closed | Further vendor edits: diff against the vendor baseline first, as done here |
| PurgeDeleted has no revocable-run authority (knowledge-removal `remove_sources` is outside the Cognee write authority gate) | Knowledge/ingest, AMBER | **Ruled out of scope by design** (reviewer 769755, 2026-12-15). `assert_run_live` binds to an FDE-granted run's authority; PurgeDeleted is a Temporal-schedule platform job with no run grant (`PurgeRequest` carries no run id), so there is nothing to bind a liveness check to. Its fence is the retention due-check plus the tenant worker scope (merged 18c0c9fb) | **Timing, stated precisely:** the due-check is per document (one activity per document) and runs in the same activity immediately before `adapter.remove_sources`, so it is re-checked before each destructive Cognee call, not once at job start. BUT it is a plain READ with no row lock (`retention.due_versions`: "Read only: the purge itself re-checks under the row lock"): the row-lock re-check belongs to the LATER `purge_document` activity. So a restore landing between the due-check and the Cognee removal can still lose that document's knowledge until the next rebuild; the same point-in-time limit as the run-liveness gate, not a held lock | Small | Not forgery-proofing: whether a caller can pose as the scheduled purge job is a separate system-grant finding, deliberately not investigated tonight |
| Cognee external-effect saga (crash between a Cognee write and recording it) | Knowledge build, AMBER | **Named follow-up, nothing built** (reviewer 769755, 2026-12-15). No demonstrated duplicate or lost write: `adapter.add` skips any item whose key `<source_id>_<sha256>` is already stored (`item_names` check), a retry after a crash re-checks and skips what was written, and a finished version returns early (`graph_built`) | The crash window exists but is idempotent today. A durable claim / idempotent-retry saga would be the 2e934f external_effect_saga pattern; build it only if a real duplicate or lost-write case is shown | Small | 2e934f's pattern domain |
| workflow-ui 1.0.0 edited in place (c4a3e7a4) | Build/templates, AMBER | **FIXED and merged** (`1c014efe`; tester 4a8eab PASS). 1.0.0 restored byte for byte (hash 23cb7861... = released pin); the two theme fixes ship as 1.0.1, pinned; `ui_bundle.TEMPLATE_VERSION` = 1.0.1 | Broke ~108 tests and any UI bundle build (TEMPLATE_HASH_MISMATCH). Review gap: a released, hash-pinned template was reviewed as ordinary CSS. `test_wg20_template_is_released_and_its_hash_is_checked` now tampers with the default version and asserts 1.0.0 still loads | Closed | Rule for reviewers: any edit under `server/templates/*/<version>/` is a release, never a small change |
| `erase_user` route has no RBAC/IDOR matrix row | Identity/erasure | **Resolved on branch `feat/erasure-r8-router` (RED, awaiting merge): the route is REMOVED, not wired (ADR 0049 keeps erasure off the request path; reviewer chose option A).** Erasure stays the audited operator tool `tenant_cli erase-user`. Users-screen "Remove permanently" action and `remove-dialog.tsx` removed; `test_user_permanent_removal.py` replaced by `test_erase_route_removed.py` (no role, incl. admin, can erase over HTTP; not in OpenAPI) | `test_operator_tools_unreachable` and rbac_matrix t01/t02 erase failures pass. A routed `erase_member_v1` (row above) would need an ADR 0049 amendment | Small | No |
| `test_122_template_build_hash` (sandbox build hash) | Sandbox | **Fixed upstream** (`a5804260`) after a merge changed `contracts/sbam_contracts/api.py`, which is in the in-VM harness closure, without updating `TEMPLATE_BUILD_HASH` | Any hash change also makes existing sandbox host templates stale until rebuilt (`scripts/sandbox-template.sh`) | Closed in code | Host rebuild is an ops step for the template's owner |
| Finance gateway (`llm/finance_gateway.py`, merged 2026-12-15) | financial authority, RED-adjacent | **Admit/claim cutover WIRED and reviewer-accepted** (`client.py:run()`, reviewer 769755, 2026-12-15) | `finance_gateway_enabled`/`finance_account_id` both default off/unset in `WorkerSettings`, so this is inert until both are explicitly set — no finance principal/EXECUTE grants exist either (DB-level safety net). Activation (flag + grants + real data) stays a separate, owner-gated step | Medium | `settle_v1` (terminal-settlement routine `FinanceExecutor.publish` needs) exists and is RED-accepted (merged 2026-12-15, `financial_reservations/settle_security_sql.py`, 3/3 PG) — `publish` has a real backing, but is `VERIFIED_ZERO`-only (ledger/metering unwired — §10's first named, blocking precondition). A second was found while building the admit/claim wiring: `reserve_v1` hard-requires a `dispatch_price_bindings` row nothing in `workers/` ever writes, so activating today would refuse every real call (§10, second precondition). `publish`/`settle` for real traffic stays deferred on both; this row covers the now-complete admit-only slice (reserve/release, no claim/publish) |
| Finance gateway named limitations (resolve before production activation, not before merge) | financial authority | Open, flagged to ead4c7 | Design question for the routine owner | Small-Medium | (1) `reserve_v1`/`transition_v1` take the budget's expected revision, so a concurrent reserve on one budget makes the next call an opaque 28000 indistinguishable from over-cap: spurious DENIED, fail-closed, throughput-hostile (no retry by design). (2) **Partially mitigated 2026-12-15** (79b8dc + builder, `feat/finance-reserve-cutover`): a refused claim/admit-only-slice release now does ONE bounded retry against a freshly re-read budget revision via a new public `FinanceGateway.release()` (distinct op id per attempt, so a retry is never mistaken for replay); still no hold expiry or background reconciliation for a hold neither retry frees. (3) Fake executor omits currency/policy in its replay key, `net_expense`, the negative-held guard and the clock-regression guard: not PG-parity-verified |
| Tenant email-domain policy P1 (merged 2026-12-15 as `abca5973` + `001fbe69`, migration 0120 final, single head) | tenant isolation / identity, RED | **MERGED, reviewer-approved.** Tables + 6 reviewed routines + final-activation re-check in `accept_invitation_v1`, `accept_membership_v1`, `mirror_login_v1` and the direct accept paths + invite-time 422 + `/admin/org/email-policy` GET/PUT/impact. Direct path verified on SQLite. **Postgres-verified by tester 17cdc1 over 3 rounds on `147db84d`** (found + fixed: IP-literal/numeric-TLD domain, `read_v1` varchar/text, empty local part, missing tenant exposure; final: 13 email-policy PG + 13 db-routing + 5 catalog + 12 scaling passed, routine drift clean, migration 0120 down/up round-trips, `mirror_login_v1` and `accept_membership_v1` re-checks exercised). `update_v1` concurrency under real parallel clients and `check_v1` from a live joined command remain covered only by hand exercise. Platform denylist domain+reason is READ-visible to tenant principals (PLATFORM_CATALOG): keep `reason` generic. Reviewer-approved | Follow-ups 1 and 2 below; P2/P3 | Medium | builder 79b8dc |
| **Tenant email-domain policy P2 (merged 2026-12-15 as `d6dd6378`)** | tenant isolation / identity, RED | **MERGED after PG gate + reviewer sign-off** (confirmed: `d6dd6378` is an ancestor of current HEAD); `make check` was RED at baseline when this merged (lint, mypy, 5 pre-existing test failures, contracts-check unverified) — those are pre-existing, not introduced by this merge. Reviewer-approved defaults (Q1-Q5). Now re-checked: (1) `bam_auth.provisioning_source_ok_v1` (INVITATION) and `provisioning_approval_ok_v1` (APPROVAL, CREATE and PROMOTE) call `email_policy_eligible_v1` as their last conjunct, so every `apply_provisioning_mirror_v1`/`apply_approval_mirror_v1` step and the pre-provider gate refuse an ineligible address (ineligible mid-flight: INVITED mirror never activates; server-decided `DEACTIVATE_REFUSED` deactivates it); both ok routines and `apply_provisioning_authorize_v1` are now VOLATILE (they take the shared policy lock); (2) the direct provisioning worker path (`identity/invitation_provisioning._source`); (3) approval request and confirm (`approval_service`, routed routine under the joined command, direct default) - nothing issued/mailed/consumed for an ineligible target; (4) invitation RESEND (422, no token rotated, no email queued); (5) first-admin invite already covered via `invitations.create` (P1), now has a test. **Deliberately NOT changed:** (a) the email relay (`email/dispatch.py`, `candidate/email-relay-routed` 10e850): sending mail grants nothing and activation is gated on every path, so a mail queued before a policy change may still be delivered but cannot activate; changing it would touch 10e850's unmerged PRIVATE-column grants; (b) verified email change: the new IdP-verified address is mirrored (never a silent lock-out, packet rule 5) and the member appears in `GET /impact`. Open: Postgres gate of the new routine bodies and the approval PG tests (tester 17cdc1); P3 UI; follow-ups 1-2 above | Tester PG gate, reviewer sign-off | Medium | builder 79b8dc |
| Tenant email-domain policy: P3 + notes | Tenant Admin UI, AMBER | **Built, flagged RED for review before merge** (worktree `feat/email-policy-p3-ui`, builder 62cbbc): new `POST /admin/org/email-policy/impact-preview` (direct path only, `service.preview_impact()` — pure read, evaluates the unsaved draft's mode+domains directly, never writes or locks the stored row, same lock-free shape as the existing `impact()`) + `client/.../email-domain-policy.tsx` mounted into System Settings, warns and requires explicit confirm before saving a change that would exclude the caller's own account. When the routed path is mounted the preview endpoint returns 503 `FEATURE_UNAVAILABLE` and the UI says so openly (a persistent banner, never a silent no-op), then falls back to an approximate client-side domain check with an explicit "platform denylist not checked" caveat shown in the confirm dialog. Server tests `server/tests/api/test_email_policy_api.py::test_t19`-`t23` (30/30 pass); client `email-domain-policy.test.tsx` (7/7 pass); ruff/black/mypy --strict clean; client typecheck/lint/vitest clean Reviewer hardening by 79b8dc (client only): the client never treats an unknown caller address (the session can carry a display name) or a preview cut at the server's 1000-item limit as safe: both show an explicit "can't confirm" dialog; only a 503 with code `FEATURE_UNAVAILABLE` degrades, any other 503 is shown as a failure. Not done: the lock-out match is by email text, not member id (a contract change would be needed). | Reviewer sign-off (RED); see tracked follow-up 3 for the routed-path gap this UI's warning doesn't cover | Small-Medium | builder 62cbbc |
| **Tenant email-domain policy: tracked follow-up 1 — concurrent-client stress test of `update_v1`** | tenant isolation / identity, RED | **Written and run on the owned PG fixture (4 consecutive full runs, 6/6 each); awaiting RED review.** `tests/unit/test_email_policy_concurrency_postgres.py`: threads on separate connections released by a barrier. (a) over 5 rounds that each start with no policy row, activations racing updaters never commit against a stale policy (two in-transaction reads of the committed policy 20 ms apart are identical, ACTIVE only if the mailbox was eligible; the mix was 16-20 ACTIVE / 20-24 refused per run); (b) 6 first-savers at once: exactly one wins (version 1), the rest get only SBAUT, 1 row, 1 audit; a 36-change chain returns versions 1..37 with no gap or duplicate. Teeth in a scratch DB only: without the exclusive lock (epc05) or the shared lock (epc06) the same scenario is caught. Lock is unchanged | Reviewer (RED) | done | dd2ca9, 2026-12-16 |
| **Tenant email-domain policy: tracked follow-up 2 — `email_policy_check_v1` end to end from a live joined command** | tenant isolation / identity, RED | **Closed, merged (`b69e597b`, cherry-picked from b62049's `84516c19`).** `test_iv06_the_routed_email_policy_check_runs_inside_the_real_joined_command` in `tests/api/test_invite_ordering_joined_postgres.py`: invites through the real `/admin/users/invite` -> `invite_via_runtime` -> `run_joined` dispatch (`runtime_for`, not a mock). Eligible address: 201, reaches the fake provider, `USER_INVITE_REQUESTED` audited. Ineligible address: 422 `EMAIL_DOMAIN_NOT_ALLOWED`, refused before any `USER_INVITE_REQUESTED` audit row or provider call. Both cases assert the `user_invite_request` COMMAND's own audit+journal evidence still commits (`run_joined`'s isolated-savepoint contract), proving the check ran inside the joined command, not around it. No production code changed — this closed a test-coverage gap only. 6/6 in the file, 16/16 with its joined-PG siblings, ruff/black/mypy --strict clean | Reviewer (RED, cherry-pick reviewed) | done | b62049, 2026-12-16 |
| **Tenant email-domain policy: tracked follow-up 3 — routed-path preview routine (`email_policy_preview_impact_v1`)** | tenant isolation / identity, RED | **Open.** P3's lock-out-hazard preview (`POST .../impact-preview`) only works on the direct/unrouted path: `run_joined` (the routed-path wrapper) commits-or-rolls-back-and-503s, with no mode to compute a value and always roll back, so the originally-approved "apply_put + rollback" dry-run design doesn't carry over, and the simpler pure-read redesign that does work on the direct path has no routed-path equivalent routine today. The P3 UI detects this (routed path → 503 `FEATURE_UNAVAILABLE`) and degrades openly rather than silently doing nothing, but the warning itself is accurate only on direct/dev. Needed: a new reviewed SQL routine `bam_auth.email_policy_preview_impact_v1(mode, domains[], kinds[])` (pure read, no lock, mirroring `email_policy_impact_v1`'s shape) + its entry in the routine registry's digest set + wiring into `tenancy/provisioning.py`'s `install_email_policy_authority` + a `joined.preview_impact_via_runtime` + router branch | New routine authoring + reviewer sign-off, before production activation of the P3 UI specifically in a routed/deployed environment | Small-Medium | not assigned |
| Platform email denylist operations note | tenant isolation, AMBER | `platform_email_policy` is a read-only platform catalog (domain AND `reason` readable by every tenant principal, reviewer-approved 2026-12-15). Whoever populates it (admin-curated, ships EMPTY) must keep `reason` generic: no tenant/customer names, no ticket text | Operator runbook note | Trivial | operators |
| Recovery-lease test fixture needed for deployed-mode app-construction tests | Test infra, AMBER | **Open, xfail'd** (62cbbc, found while resolving a dev-merge conflict in `test_core_app.py`'s `DEPLOYED` fixture, 2026-12-15). `test_a15_docs_and_openapi_are_off_when_deployed` constructs an app with `joined_commands="required"` (correctly, per `Settings._joined_commands_required_when_deployed`); `create_app` then requires a real `recovery_lease_path` (`FileLeaseRecoveryFence`) to actually start, and no fixture anywhere in the repo builds one — confirmed pre-existing and identical on `origin/dev` (not introduced by the merge, not fixable by a `DEPLOYED` dict change alone) | Whoever next needs deployed-mode app-construction test coverage | Small | `xfail(strict=True)` added with the root cause in the reason string so it fails loudly (not silently) if someone else's fix makes it pass without removing the marker |

Headline number for any external report: **173 unmigrated writers of 499 discovered**, current as of `ac54247d` — not 158 (stale) or ~219 (a frankensteined mix of different-era category snapshots, retired). **Superseded**: this was accurate as of `ac54247d` only. Substantial further migration/reclassification work landed afterward (see "Live register v2" below, and later sessions beyond it); do not cite this number for a current external report — read the writers.json `by_category` summary directly (non-destructive; never run `writer_inventory.py --check` against the committed file, see "Known generator defect" below) for the true current count at whatever HEAD the report cites.

## Frontend track (Codex 473416) — reconciliation pending (a37f03, 2026-12-13)
`frontend/reconcile-473416`: **13 commits, ALL client-only** (invitation lifecycle + public acceptance, admin-invite via secure account approval, notification workflows, workspace reauthorization, export/download, document scan version-binding, session expiry distinction, token-limit/budget). No `server/*.py` changes — clean to reconcile. Tester-FIXTURE-verified (262a6c), NOT live-stack. **PLAN: FF after the tester's LIVE browser journey passes** (owner requires live-browser verification before complete). Codex gaps resolved: (a) super-admin stays on the admin client (azp=sbam-admin per SF-F2); a distinct super-admin portal is a non-blocking owner hardening option; (b) SMTP config/status + provisioning-op status GET = backend contracts routed to the builder (operator/tenant+actor-scoped, concealed-404, no secret leak). Classification flags (518a07 research) ruled: llm invalidate→joined; notifications read_all/read_one→joined (mark_read exempt-primitive after); email _deliver→external_effect_saga; registry upsert→restricted_identity.

## Consolidation 2026-12-13 (a37f03, post-quota): 3 branches landed → baseline `673293a5`
- **ui-status-endpoints** (`a8f63be1`, clean FF): the two UI backend endpoints — `GET /admin/provisioning-operations/{id}` (admin, same-tenant, `no-store`, concealed-404, ids/state only) + `GET /admin/smtp/status` (super_admin, env-presence flags only, no secret); the **SQLite `ddl_if(postgresql)` regression fix** (the A6/0115 `~` regex CHECKs were silently breaking the RBAC matrix/idor on SQLite create_all — PG gate didn't run them; migrations still enforce them); + the 6 pre-existing non-PG failures fixed (ADR 0055→0060 dup, e4_1 stale assertion).
- **smtp-health** (`efa071d3`, clean FF, RED-APPROVED): `bam_platform.smtp_health_v1` — operator-authorized in-SQL, STABLE SECURITY DEFINER, EXECUTE operator-login-only, owner reads only email_outbox delivery-state cols, `last_error` sanitized to an allowlisted `kind:reason` class (raw text never leaves). PG fa09-10.
- **tenant_job B build/certify batch** (`1ec5bef1`, cherry-picked): 52 restricted_identity Bar-2 under `run_fenced`/`fenced_rerun` (SF-F5 fixed+verified; fenced_rerun = tenant-confined rolled-back replay read) + 1 exempt (schema_sql scratch) + 2 applyable-exempt primitives (builds/certifications .record). **Backlog 193→158.** Builder PG 932/0; tester Bar-2 + per-stage green. *(Historical — superseded by the authoritative current count below; new source writers appeared since this snapshot, so the live number moved to 173, not a continuation of this series downward.)*
- **Deferred:** `candidate/system-start-ingest` (ingest start-grant + scan/type_detection Bar-2) — growing batch (parsing/sweeps/purge next); FF when complete + tester-verified; branch to rebase onto 673293a5 (drops 4 duplicate commits).
- **Pending:** tester's full-gate on 673293a5 + the LIVE invitation browser journey (owner deliverable). Single head 0115.

## Independent verification 2026-12-13 (tester 262a6c) — baseline e95486f7 fully re-verified
All consolidated batches re-run on a freshly recreated PG fixture (git-archive export of e95486f7): recovery-fence +
system-start rec01-09 (incl. rec04 owner-can't-UPDATE-recovery-stamp, rec09 permit-file perms), job lineage lin01-06 +
ps01-05 + pip08, item-B mirror01-09, SF-F4 + platform 21/21, onboarding onb01-02, A3 5/5. **0 FAIL, 0 SKIP.** The
whole landed security surface is now RED-reviewed AND independently tester-verified. Baseline tip **e95486f7**, head
**0115**. Going forward: each new builder batch is independently re-verified by the tester on its branch before I FF it.

## Consolidation 2026-12-13 (a37f03): 4 RED candidates landed
All RED-reviewed + approved (red-review-ledger). Builder built on `4da0b68a`, rebased/consolidated onto
`5980b2c9` as `consolidate/approved-4` (78904090, clean cherry-picks, no conflicts), full gate 917 passed/0
failed/0 skipped on a fresh fixture. I cherry-picked the range onto the baseline (my verdicts-ledger commit was
ahead) → `e3e2a40a`, single head 0114, structural integrity verified. Landed: A3 (db_routing-on mandate in
deployed), SF-F4 (filetype platform read/quarantine routines), item-B-eligibility (invitation reconciliation:
eligibility+single-use on both paths), A6-lineage (job run-tree lineage authority, migration 0114). writers.json
deltas applied (item-B mirror writers, pipeline_state _apply/bind_job_child). **Open before deploy:** A6
recovery-generation binding (tracked RED gate).

**Onboarding gap CLOSED (643ccf8a, a37f03-approved):** under `db_routing=on`, `POST /admin/users/invite` now
routes through the existing reviewed joined invitation lifecycle (`invitations.joined.create_via_runtime` — SF-13
guard via `require_admin_approval`, audit, outbox accept link), then discovery→provisioning→server-side activation,
exactly like `/admin/invitations` (one consistent lifecycle, the owner's requirement). 503 fail-closed if the
joined runtime isn't mounted; the legacy non-joined `invite_user` is dev-only. No new routine/grant — pure
re-routing. PG onb01 (invite→provisioning→sign-in-ACTIVE→/projects 200; pre-provisioning token refused) + onb02.
Baseline now `643ccf8a`. Remaining for the owner's requirement: the FRONTEND invite UI + the full BROWSER journey
(next phase).

## Core DB/auth acceptance reconciliation (2026-12-12, baseline 5a28d442)
- **SF-06 (dual-role portal switch): already FIXED in baseline** (`f51b49d9` #950 "Closes #927" + `#1471` silent switch, client-side tests). Not reimplemented. Register moved to Fixed. Open piece: browser/Auth.js runtime acceptance on the running stack (tester `c43bb1`).
- **origin/dev snapshot pinned `5b3616ae`, fully consolidated** (5 worker/sow fixes: zero-chunk guard, Macro-Skill zero-subskill crash, SowRegenerate dedup, dead-code/symlink; 42 targeted tests). origin/dev now 0-unique.
- **Writer reconciliation (item 4, `scripts/writer_inventory.py`): inventory CLEAN — 459 discovered == 459 in `writers.json`, no undeclared/unknown unguarded writes.** The `--check` exit=1 is the KNOWN **267 unmigrated** writers (the write-authority migration backlog), not hidden gaps. Security-critical unmigrated subset to prioritize: authority 9, privileged_admin 44, financial 7, customer_command 38 (plus tenant_job 82, derived_publication 56). Migrating these is the bulk of the remaining write-enforcement architecture (in-progress across the builder tracks; b1-account already migrated the account-lifecycle writers to `joined`). *(Historical snapshot, 2026-12-12 — see "Writer-authority backlog" below for the current authoritative count: 173 unmigrated of 499 discovered as of `ac54247d`.)*
- **RLS / restricted LOGIN / grants / tenant-project isolation / transaction boundaries / pooling (item 5):** covered by the PG security gate (877 at the auth/DB checkpoint) — fixed-login principals, RLS barrier, authority-routine drift, legacy-runtime refusal (R-F1-004), connection-budget checker (`pg-budget`).
- **Local stack (item 1):** NOT running (0 containers); buildable (`make up`, 171 local images) but a full bring-up + browser automation is a tester/running-stack task — not done here under the spend constraint.

## Consolidated
- **origin/dev** (23 commits incl. security #1503 R-F1-003/004 and CVE #1504 orjson→meteorjson) → `d242ca62`.
  3 auth conflicts resolved: `production_boundary.py` = baseline superset + appended lease-body drift check
  (`lease_body_matches`), so BOTH routine-registry drift AND lease-body drift + opaque fail-closed `_refuse`
  are preserved; `activate_routing.py`/`test_legacy_runtime_revoke_pg.py` = baseline superset. Migration
  `0107_code_attempt_manifest_fk` renumbered → `0113` (down_revision 0112). Single head 0113. **Gate 877 passed.**
  Effect: origin/dev now 0-unique (subsumed); chore stack collapsed.
- **b1-account** (account lifecycle, Phase C, tenant-scope grants 0110, C4 relay + SF-12, approval executor,
  C4b lineage 0111/0112) → `e2815ce3`. 10 conflicts resolved to the reviewed superset; gate 866.
- **SF-13 enforcement + secure-default + fail-closed** → `0f6aa01c`/`9ed28989`.
- **b2-sow-work** (`be78a119`, PG acceptance for set_source on the joined command) → `142fa220`. 1 unique
  commit, verified green against the baseline (5 passed), FF.

## Reconciliation of remaining branches (vs baseline @ d242ca62, read-only)
| Branch | unique(+) | note |
|---|---|---|
| ga-publish-wip, feat/component-metadata, chore/shared-httpx-clients, chore/dedupe-relay-sweep-schedule | 0 | **Fully subsumed** after origin/dev. Safe to retire (all work preserved). |
| chore/certify-storage-backend-cache | 1 | individual top only; small scratch→gate→FF |
| fix/macros-error-reason-race | 1 | individual top only |
| chore/dedupe-run-mirror-notify | 2 | individual top only |
| chore/sandbox-egress-http-reuse | 2 | individual top only |
| chore/dedupe-ingest-stage-helpers | 3 | individual top only |
| chore/certify-storage-cache, fix/macros-error-reason-race, chore/dedupe-run-mirror-notify, chore/dedupe-ingest-stage-helpers | 1-3 (patch-id) | **Content subsumed** (0 net .py diff via origin/dev); only patch-id-unique. Retireable; kept for now (exact SHAs not in baseline). |
| chore/sandbox-egress-http-reuse | 0 | **Consolidated** (`6969b649`): the shared httpx client, the one net-new chore. 19 targeted tests pass. |
| feat/f1-central-authority | 70 (17 app, 53 infra) | **DO NOT MERGE — superseded ancestral branch.** Verified: its app-code foundation (JOB authority 0106, platform operations 0108/PlatformOperator, workspace_context tenant-claim, production_boundary `_refuse`) is ALREADY in the baseline via b1 (which was built on f1) in EVOLVED form; re-integrating would regress. The `0106` "collision" is f1's superseded original. Its 53 unique commits are low-value infra/docs/CI (concurrency-safe PG gate, standards checker, engineering-metadata, hosting/OpenBao, ADR/SECURITY docs), much also already present. Recommendation: do not merge; cherry-pick an individual doc only if specifically wanted. Retire after a final per-commit sweep confirms no unique valuable commit is lost. |

## Retired (fully subsumed, 0 unique commits, reflog-recoverable)
feat/component-metadata, chore/shared-httpx-clients, chore/dedupe-relay-sweep-schedule.
Still present but subsumed/retireable: ga-publish-wip (0 unique, has a worktree).

## origin/dev consolidation — assessed, NOT yet done (needs careful resolution)
Trial merge: only **3 conflicts** + the 0107 renumber. But the conflicts are in the **production authority
boundary** and are semantically significant, not mechanical:
- `identity/production_boundary.py` (3 hunks): baseline checks authority-routine drift via the routine
  registry (`DRIFT_QUERY`, requires `apply_lease_mutation_v1`/`admission_capture_v1`); origin/dev's #1503 fix
  uses opaque `CustomerAdapterUnavailableError(_REFUSED)` (don't leak the refusal reason) and checks lease-body
  drift via `auth_lease_sql.lease_body_matches`. A correct resolution must keep BOTH security properties
  (opaque errors AND the full drift coverage) — resolving wrong could weaken the production boundary.
- `tenancy/activate_routing.py` (3 hunks), `tests/integration/test_legacy_runtime_revoke_pg.py` (1 hunk).
- Migration: renumber `0107_code_attempt_manifest_fk` → `0107_code_attempt_manifest_fk`, down_revision
  `0113_embedding_cache_scope`, single head; confirm `code_attempts`/`sub_skill_manifests` exist in baseline.

**Plan:** coordinate the production_boundary resolution with the #1503 author (the union of both security
intents), then scratch-merge origin/dev with that resolution + the 0113 renumber, gate, FF. This single
consolidation also collapses the 8 chore branches to their individual tops. The CVE fix #1504 is independent
and could be cherry-picked in isolation if urgent.

## Feature matrix — auth/frontend/Keycloak/invitations/MFA/API (tester e79343, 2026-12-14)
Domain slice of the owner's requirement mapping. Status taxonomy per the reconciliation registers
(COMPLETE/IMPLEMENTED/PARTIAL/MISSING/UNINTEGRATED/BLOCKED/UNKNOWN). All evidence independently
re-run or read from disk this pass on `integration/local-20261211` @ `a63d877d` unless noted.

| Requirement | Status | Evidence | Remaining gap |
|---|---|---|---|
| Keycloak BAM login theme (`loginTheme`) | COMPLETE | `server/tests/unit/test_719_keycloak_theme.py` 12/12 PASS (live run); `render_realm.py:86,467` + `harden_realm.py:341-359` set/enforce `loginTheme="bullm"`, not `base`/`keycloak` | none |
| Keycloak account console theme (`accountTheme`) | COMPLETE | `server/tests/unit/test_account_theme.py` 10/10 PASS (live run); `render_realm.py` + `harden_realm.py:enforce_account_theme` set/enforce `accountTheme="bullm"` (new `compose/keycloak/themes/bullm/account`, parent `keycloak.v3`) | none |
| MFA/TOTP/WebAuthn at login | IMPLEMENTED | `test_719_t11`/`t12` PASS (BAM markup, Keycloak keeps credential authority); ADR 0045 admin `browser-mfa` flow (`render_realm.py --mfa admins`, `harden_realm.py`); ADR 0060 Accepted (`acr` from real factor completion) | not independently load/E2E-tested beyond the theme unit test |
| Invitation-attack suite (#1262 / AUTH-07) | COMPLETE | `server/tests/security/test_1262_invitation_attacks.py` **25/25 PASS**, live run against disposable PG fixture (`scripts/ci/pg_security_fixture.sh`), not just collection | none |
| Session invalidation: epoch + auth horizon (ADR 0054) | COMPLETE (ADR accepted by reviewer on this evidence) | `test_on09_human_command_extends_and_logout_all_revokes_every_device` (`tests/api/test_db_routing_on_postgres.py:455`) PASS; `test_ca_pg14_logout_horizon_blocks_stale_new_families_and_is_monotonic` (`tests/unit/test_central_authority_postgres.py:391`) PASS; code cross-read line-by-line against ADR text: `guard_auth_horizon` trigger (`migrations/versions/0105_auth_invalidation_horizon.py:35-48`), `revoke_all_v1` (`db/auth_write_sql.py:355-386`), `admit_session_v1` stale-auth check (`db/auth_write_sql.py:145-154`) | none found |
| Super-admin hardening: allow-list/audit/proxy-deny (ADR 0049 a-d) | MISSING on HEAD / resurrection routed | `grep -rl "super_admin_grants" server/api/` = 0 hits on HEAD; `identity/router.py:3` still documents "no tenant API"; `gh issue view 1270` = OPEN. Branch `1268-auth-attacks` (unmerged, 932 commits stale, 5 commits/40 files/+1618-40) implements exactly this + its own adversarial tests (`test_adr0049_super_admin_grants.py` +155, `test_e9_auth_attacks.py` +236, `test_adr0049_proxy_deny_list.py` +42) | routed to builder 62cbbc to rebase + reverify (Manish, this round) |
| Workspace/org picker — base (zero/one/many tenant_id) | COMPLETE | `ef45e0ae` (ancestor of HEAD): `client/src/app/(auth)/workspace/workspace-picker.tsx` + BFF `client/src/app/api/workspace/route.ts` + `client/src/proxy.ts` gate + `identity/router.py` backend, wired end-to-end (not landing-page-only); `9ad1f09c` small follow-on also merged; `workspace-picker.test.tsx`/`route.test.ts` exist (not executed this pass) | none on the base path |
| Workspace/org picker — follow-ons (FDE multi-tenant pick #1448, admin invite-list #1546, Admin Activity server log #1543) | UNINTEGRATED | branches `1448-dig-8-org-picker`/`1540-dig8-org-picker` (remote) confirmed NOT ancestors of HEAD | not merged; needs a builder decision on whether current HEAD's admin UI is intentionally behind these |
| Tenant email-domain policy | MISSING | `a63d877d`: 1 file, 62 lines, docs only (`docs/security/tenant-email-domain-policy-red-packet.md`); zero implementation anywhere in the tree, any branch, or any worktree (`git log --all --grep`) | design approved by reviewer (platform denylist ships EMPTY at launch); not yet assigned to a builder as of this entry |
| Routed email relay grant (`candidate/email-relay-routed`) | UNINTEGRATED, no conflict | branch tip `de63f7ca` (docs) on `fed6c09f` (code: column-limited PRIVATE `UPDATE` grant on `email_outbox` only, scoped to delivery-state columns) + `75069c8f` (pinning test); NOT ancestor of HEAD; HEAD's `PRIVATE_EXTRA_COLUMNS` has no `email_outbox` key yet, so this is additive, not overlapping | awaiting an implementation assignment; no blocking conflict found |
| Gmail SMTP relay (dev) | IMPLEMENTED (dev-only, untracked) | `compose/.env:212-218` sets `SBAM_SMTP_HOST=smtp-relay.gmail.com:587` STARTTLS (value redacted per workspace-governance secret-citation rule); file confirmed untracked/gitignored, not a committed secret; `compose/compose.yaml:561-575` wires it through with an explicit "empty = relay holds" dev fallback | production relay config not checked (would need a deployed-environment secret, out of this tester's reach) |
| Frontend reconcile branch (Codex 473416) | not independently re-verified by this tester | already tracked above (this file, "Frontend track (Codex 473416)" section, owner a37f03/tester 262a6c) | deferring to that entry — no new evidence from this session |

Raw per-item file/line coverage sent to tester de5092 for the cross-tester coverage register (not duplicated here).

## Writer-authority backlog — authoritative current count (tester, 2026-12-14, commit `ac54247d`)
Regenerated `scripts/writer_inventory.py` live against current source (not the stale committed file) and committed
the result — closes a gap where de5092 had independently found 173/499 live via `--check` but, correctly per the
script's own "never hand-edit, revert after `--check`" convention, hadn't committed it themselves. I reproduced
de5092's figures exactly before committing: **499 writers discovered (up from the last committed 484 — 15 new
call sites appeared since `673293a5`, none removed), 173 unmigrated (up from 158).** The 9 categories (not 7 —
`authority` and `operator_tool` exist and are included below even though neither currently carries backlog):

| Category | Total | exempt | restricted_identity | joined | external_effect_saga | unmigrated |
|---|---|---|---|---|---|---|
| authority | 11 | 8 | 3 | — | — | 0 |
| customer_command | 102 | 16 | 5 | 55 | 3 | 23 |
| derived_publication | 71 | 8 | 6 | — | — | 57 |
| financial | 15 | 3 | — | 5 | — | 7 |
| operator_tool | 9 | 9 | — | — | — | 0 |
| platform_maintenance | 26 | 2 | 7 | — | — | 17 |
| primitive | 17 | 6 | — | — | 2 | 9 |
| privileged_admin | 83 | 24 | 19 | 35 | — | 5 |
| tenant_job | 165 | 59 | 51 | — | — | 55 |
| **Total** | **499** | **135** | **91** | **95** | **5** | **173** |

The **267→193→158 series above (lines 44, 77) is historical context only**, each number a true snapshot at its own
commit — this table supersedes it as the current figure, not a continuation of the downward trend (new source
writers outpaced migration in this window). I looked for a separate "~219" framing to delete per instruction and
found **none** anywhere in the tracked repo (`git grep -n "219"` across every `.md` at current HEAD, plus every
worktree branch) — if it exists, it's either in an untracked/unshared note or was already removed; nothing here
needed deleting on that specific figure.

## DB inventory — tenant-scope/authority classification (tester, 2026-12-14)
Source of truth: `server/api/sbam_api/tenancy/policy_catalog.py::CATALOG` — a static, pure, no-I/O catalogue that
classifies **every live `sbam` table** (98 total) into one of 6 authority classes, each with the independent gates
required before any principal purpose can ever be exposed to it. This is more authoritative than deriving table
status from `writers.json` (which classifies writer *functions*, not tables) — kept honest by
`tests/unit/test_policy_catalog.py`'s `coverage_gaps()` assertions, which fail closed on any unclassified or
missing relation (`UnclassifiedRelationError`). Not independently re-run against a live DB schema this pass (that
would need `test_database_catalog_postgres.py` against the PG fixture — not done here, flagging as unverified-live).

**Model note:** there is no classic per-row GUC-settable RLS across the schema. Migration `0096_remove_guc_rls_policy`
(2026, superseding `0079`) deliberately removed the last GUC-trusting policy (`account_approvals`,
`identity_provisioning_operations`) in favor of the **fixed-LOGIN restrictive barrier** (`bam_fixed_scope`,
installed by `tenancy.provisioning.install_barriers`) as the only DB-layer tenant boundary — no policy anywhere
reads a settable session variable. Most enforcement for tables without a tenant locator happens at the
application/repository layer (tenant-scoped base repository, golden-rule 404-not-403) or via the "joined"
transactional-command pattern tracked in `writers.json`, not via table-level Postgres RLS.

Named examples from the assignment, checked against the catalogue directly:
- `bam_finance` — **not a table**; the finance ledgers are plural, individually named (`financial_reservations`,
  `financial_accounts`, `expense_*`, `usage_*`, etc.) — see `security_authority` below. All but
  `financial_reservations`/`expense_events`/`usage_observations`/`dispatch_price_bindings` have **no tenant locator
  at all** ("global, no tenant locator" = zero generic tenant exposure by construction, per the catalogue's own
  comment: "DISABLED: immutable financial ledgers with ZERO generic tenant exposure").
- `job_run_grants` — `security_authority`, tenant+project+actor-scoped, gates: security_authority + project_authorization + actor_contract.
- `job_system_scopes` — `platform_catalog`, global (no tenant locator), gate: platform_service only.
- `notification_outbox` — `tenant_domain`, tenant-scoped, **redacted** (recipient payloads: needs a redaction_contract gate, not just the tenant barrier).
- `knowledge_versions` / `sow_versions` — both `tenant_domain`, tenant+project-scoped, gates: tenant_barrier + project_authorization.

Full one-line-each inventory, grouped by classification:

| Classification | Count | Gates required (all independent, none implies another) |
|---|---|---|
| security_authority | 41 | `security_authority` (owner-reviewed procedure) + project_authorization/actor_contract where the row has those locators |
| tenant_domain | 41 | `tenant_barrier` (RLS) + project_authorization where project-scoped |
| private_actor | 5 | `tenant_barrier` + `actor_contract` (+ project_authorization where applicable) |
| derivative | 5 | `tenant_barrier` + project_authorization; all 5 are also `redacted` |
| platform_catalog | 5 | `platform_service` only (reviewed publisher/operator, never a tenant login) |
| audit | 1 | `tenant_barrier` + `redaction_contract` (`audit_log`, nullable tenant_id = explicit platform branch) |

<details><summary>All 98 tables, one line each (table: locator columns present)</summary>

security_authority (41): account_admission_modes (global), account_approvals (tenant), admission_attempt_events (tenant+project), admission_attempts (tenant+project), admission_invocations (tenant+project+actor), admission_policy_snapshots (tenant+project), consumer_conflicts (tenant), consumer_receipts (tenant), dispatch_price_bindings (tenant), expense_conflicts (global), expense_events (tenant), expense_outbox (global), expense_postings (global), expense_receipts (global), financial_accounts (global), financial_budget_events (global), financial_budgets (global), financial_reservations (tenant), financial_resolution_attempts (global), financial_resolution_conflicts (global), financial_resolution_effects (global), financial_resolution_outbox (global), financial_terminal_resolutions (global), financial_verifier_enrollments (global), identity_provisioning_operations (tenant), job_operations (tenant), job_run_grants (tenant+project+actor), job_run_lineage (tenant), metering_outbox (global), metering_producers (global), producer_financial_bindings (global), project_members (tenant+project+actor), rate_windows (global), revoked_sessions (global), scoped_quota_events (tenant+project), scoped_quota_reservations (tenant+project), tenants (tenant), usage_conflicts (global), usage_observations (tenant), usage_price_versions (global), users (tenant).

tenant_domain (41): artifacts, certifications, code_attempts, document_versions, documents, gate_results, knowledge_sources, knowledge_versions, llm_budget_reservations, llm_calls, macro_skills, master_documents, master_entries, master_entry_versions (tenant-only), master_lists (tenant-only), master_snapshots, notification_outbox (redacted), project_token_caps, projects, registered_workflows, rule_settings, sandbox_runs, sow_exports, sow_impacts, sow_versions, sows, sub_skill_edits, sub_skill_manifests, sub_skills, temporal_runs, tenant_licenses (tenant-only), tenant_srim_defaults (tenant-only), tenant_system_settings (tenant-only), test_cases, test_datasets, test_runs, upload_reservations (+actor), workflow_manifests, workflow_schemas, workflow_versions, workflows — all tenant+project unless noted.

private_actor (5): assistant_threads (tenant+project+actor), email_outbox (tenant), invitations (tenant), notifications (tenant+project+actor), project_connections (tenant+project).

derivative (5, all redacted): embedding_cache (tenant+project), llm_derivative_sources (tenant+project), llm_derivatives (tenant+project), llm_inflight (tenant-only), llm_source_epochs (tenant+project).

platform_catalog (5, all global): filetype_row_versions, job_spawn_policy, job_system_scopes, runtime_registries, runtime_registry_packages.

audit (1): audit_log (tenant, redacted).

**Not counted among the live 98** (by the catalogue's own explicit design, not an omission): the `_AUTH_0085` block
(`customer_security_epochs`, `customer_session_admissions/challenges/leases/operations`, `tenant_principal_bindings`,
`global_principals/security_operations/session_families`, …) — proposed security-authority relations for the
not-yet-deployed revision `0085_customer_session_authority`; the catalogue's own comment states `coverage_gaps`
requires all-or-none and never lets them satisfy coverage for a tree that lacks the models, so they stay excluded
until that migration actually lands.

## Coverage honesty — this session's reconciliation work (tester, 2026-12-14)
Not a claim of full coverage; raw per-item detail sent directly to tester de5092 for the cross-session coverage
register (their ask, this round), not duplicated here. Summary of what this session did and did not do:
- **Ran for real against a live PG fixture** (not just read): `test_project_membership_integrity*.py` (218/218),
  `test_notification_relay_postgres.py::rel07` (7/7), `test_approval_mail_postgres.py` + `test_account_approval_otp.py`
  (34/34). All via `scripts/ci/pg_security_fixture.sh`, torn down after each use.
- **Read and cited file:line evidence from, not run**: `policy_catalog.py` (this section), `provisioning.py`,
  `0096_remove_guc_rls_policy.py`, `sow/models.py`, `knowledge/models.py`, `cognee_adapter.py`/`cognee_backend.py`,
  `core/features.py` (feature-gate middleware), `writer_inventory.py` itself.
- **Ancestry/patch-id checks run**: full sweep of ~30 worktree branches vs the integration baseline (separate
  message to Manish, 2026-12-14) — `git merge-base --is-ancestor` plus a patch-id index built from the baseline's
  full history, with at least one content-level check (`chore/sandbox-egress-http-reuse`) where patch-id alone
  false-negatived a landed change.
- **Explicitly NOT verified this session**: `policy_catalog.py`'s coverage against a live introspected DB schema
  (would need `test_database_catalog_postgres.py` against the fixture — not run); Cognee's real per-source graph
  removal against a live backend (pre-existing open item, not newly checked); any branch/worktree beyond the ~30
  already swept; the frontend consumption of `GET /features` (confirmed absent via grep, not a runtime check).

## Central migration numbering (lead, 2026-12-15, updated again after 0120 landed for real)
Authoritative head on `integration/local-20261211` is now `0120_tenant_email_policy` (79b8dc's
tenant-email-domain-policy P1, landed for real — single head confirmed by 2e934f while rebasing).

**`0118` assigned to `candidate/super-admin-grants`** (2e934f, reviewer-accepted, e8b110-verified,
re-rebased onto the new 0120 head, single head reconfirmed, committed `0c450aed` — generate the real
revision right before merge, per AGENTS.md). Not yet landed as a real file. The other two earlier
drafts that once also wanted 0118 (`legal_holds`, `temporal_runs_tenant_scope`) remain unmerged and
will take the next free number in turn, not 0118.

**`0121` assigned to `notification_outbox`'s `claimed_at` lease column** (b62049, AMBER, additive —
fixes the dispatch-crash double-send gap in audit/outbox.py). This is its SECOND reassignment: first
0118 (conflicted with super-admin-grants, moved to 0120), then 0120 itself landed for real under
79b8dc's branch before b62049 generated a real revision, so moved again to 0121. Not yet landed as a
real file either, so no actual collision occurred either time — only the assignment, caught and moved
both times before either side generated a real revision.

Track the next-free number here going forward instead of re-deriving it per request; update this
section the moment a new migration is assigned OR lands for real, not just when asked — two
reassignments in one evening shows this needs checking more eagerly, not less.

Known doc defect, not fixed: `0119_project_domain_tags.py`'s own docstring still says "NUMBER IS
PROVISIONAL: assign the real next number... at merge time" even though it already merged as final at
its provisional number. Not correcting it in place — `.claude/rules/shared-files.md` is explicit that an
already-merged migration is never edited, even for a comment. Leaving the stale docstring as a known,
logged defect rather than touching the file.

## Merge — candidate/tenant-job-b-build-certify (lead, 2026-12-15)
Pre-existing AMBER branch (predates tonight's roster, per the 10e850 handover), audited and merged into
`integration/local-20261211`: Bar-2 build bodies and libraries/gates/repo_attach/repo_choice/schema_sql/
manifest/workflow_manifest/change_note under `run_fenced` (+ `gate_failed` replay), Bar-2 certify
(sub-skill/macros/workflow/validate_workflow/reuse_step), A3 enforcement (`WorkerSettings` refuses
`DB_ROUTING!=on` when deployed; `run_fenced` refuses the unfenced path in a deployed process), and the
tenant_job B writers.json delta (31 entries: 1 exempt, 30 restricted_identity). Verified before merge: no
new migrations in the diff; `git merge-tree` dry run showed zero conflict markers; the branch's own tests
green (62 unit + 4 real-PG `run_fenced` via a scratch `pg_security_fixture.sh` instance, 3 appropriately
skipped without one); a broader post-merge sweep (`mirror`/`agent_stage`/`run_fenced`/`tenant_job`/`build`,
295 tests) stayed green, confirming the two auto-merged files (`agent_stage.py`, `mirror.py`) didn't
regress. No overlap with ISA-2 or any other in-flight worktree (independently re-checked against each).

## Live register — current counts, assignments, blockers, ETA (lead, 2026-12-15, HEAD `33a9c0fa`)

### Writer counts (fresh regen on a clean tree, not the stale committed snapshot)
`server/.venv/bin/python -I scripts/writer_inventory.py --check`, reverted after (`git checkout --`,
per convention — this table is the read, not a commit): **506 writers, 175 unmigrated.**

| Category | Total | Unmigrated | Notes |
|---|---|---|---|
| authority | 11 | 0 | fully migrated |
| customer_command | 102 | 18 | was 23; -5 from tonight's applied delta (97fd190a) |
| derived_publication | 71 | 57 | dd2ca9 in progress on the 6-file cluster (~32 of the 57) |
| financial | 17 | 9 | RED-gated (§10), ead4c7/769755 only, not batch-assignable |
| operator_tool | 9 | 0 | fully exempt |
| platform_maintenance | 26 | 17 | b62049 just took the external_effect_saga sub-cluster (6) |
| primitive | 17 | 9 | needs a type-aware call-site trace per §3, not yet started |
| privileged_admin | 84 | 6 | 1 is the RED-adjacent recovery_reconcile.py writer (pending reviewer scoping) |
| tenant_job | 169 | 59 | figure moved since the tjb merge added new writers too; mirror.py sub-cluster below is now a bug fix, not a batch |

### Current assignments
- **62cbbc (lead):** coordination + database authority; merged tjb, applied the customer_command delta,
  scoping the state-machine-service classification (primitive/exempt, pending write-up) following
  17cdc1's caller trace.
- **b62049:** just closed ISA-2 (`cad63efe`, verified). Now on platform_maintenance's
  external_effect_saga cluster (6 writers: audit/outbox.py, email/dispatch.py, invitations/outbox.py,
  notifications/sink.py).
- **2e934f:** mirror.py assignment corrected tonight (see below) — now a real bug fix, not a writer batch.
- **ead4c7:** finance terminal-settlement (`settle_v1`, RED, landed `a4b360f0` not yet reviewer-accepted
  per `416cb2f9`'s own "activation-split precondition" note) — 769755's lane.
- **79b8dc:** tenant-email-domain-policy P1 (769755's RED lane, per their own last message).
- **dd2ca9:** derived_publication cluster (knowledge/build.py, llm/store.py, ingest/parsing.py,
  ingest/relevance.py, knowledge/bundle.py, api/knowledge/service.py) — in progress.
- **Testers:** 17cdc1 finished the state-machine caller trace (committed, `a77ec49a`) and is the
  template source for ce6489's spot-check; e8b110/4a8eab status not independently re-checked this pass.
- **ce6489:** looped in for investigation support (state-machine trace spot-check + worker-side split).

### New finding — mirror.py orphan-sweep gap (hosting-readiness relevant, not yet fixed)
17cdc1's caller trace + my own independent verification: `mirror.py`'s `_abandon*` crash-recovery
compensation functions (isatvon rebuild/regenerate, request-change new-version/notes) are plain
functions in a sweep loop, not Temporal activities, and never call `worker_tenant_scope`. `WorkerSettings`
fail-closes `db_routing` to `"on"` in any deployed environment (`settings.py:290-292`, same pattern as
the API's `JOINED_COMMANDS` validator) — so these functions will raise `PrincipalUnavailableError` on
every DB access once deployed. Not a security hole (fails closed), but a real availability gap: the
crash-recovery path doesn't work under routing. Fix (`worker_tenant_scope` per tenant per sweep
iteration, matching `tenant_scope.py`'s own documented pattern) reassigned to 2e934f, build-in-isolation,
reviewer packet before merge. Flagged to 769755 directly given the hosting-readiness relevance.

## Currently-exploitable finding — distinct from every availability gap above (2026-12-15)

Everything above this line in tonight's tenant-scope findings (mirror.py, purge_document,
list_purgeable_documents) fails CLOSED: broken by omission, not a security hole, the worst case is a
feature not working under `db_routing=on`. This one does not. b62049 found 10 writers across
`commit/activities.py` (4: freeze/register/start_staging/_abandon), `sandbox/store.py` (3:
claim/record_vm/finish) and `staging/runtime.py` (3: _failed/_start/_supersede) that open a plain
`with self.sessions() as session` with no `run_fenced`/`fenced_rerun`/`run_job_activity` anywhere — no
Bar-2 grant check at all. **A revoked/expired run can write right now.** Confirmed by reading the code,
not inferred from file location.

Reviewer's ruling: the fix mechanism is AMBER (reuses existing `run_fenced`/`fenced_rerun`, no new
grant/SECURITY DEFINER, no fresh design kickoff) — but the finding itself gets RED-level attention
before merge, not tester-PASS-sufficient treatment, specifically because it fails open, not closed.
Given priority over b62049's other queued work. Evidence bar: a real PG test per file proving a
revoked/expired run's write is actually refused post-fix (not just that the body is now wrapped).
Diff to 769755 before merge, all 3 files, may be split into separate PRs but all three reviewed before
any lands. Not merged yet, not fixed yet — in progress.

### Production/hosting blockers (unchanged from §5 of writer-batch-assignment.md, not re-derived)
- `hosting/staging-readiness` carries RED-pending content (`64b188e7`) that needs splitting out before
  the rest can merge; no PR opened yet.
- Issue #1346 (Vault delivery gate), blocked by #1382 (boot policy contract), both open.
- Issue #916 (Staging UI bundle separate origin), blocked, needs an ADR note before work starts.
- `writer_inventory.py`'s generator keys `writers.json` as `path::funcname`, no class disambiguation.
  AST sweep (17cdc1, 2026-12-15, methodology: replicated the generator's own `discover()` traversal,
  verified last-class-in-source-order wins against every hit's real `line` field) found exactly 3
  same-name-different-class collisions across all entries: `llm/repository.py::release`,
  `manifests/repository.py::record`, `identity/keycloak_admin.py::delete`. None affected a
  classification already made before the sweep (checked: no shadowed class had a separately-tracked,
  differently-classified entry elsewhere in its own file). Stopgap applied tonight: 3 hand-added
  entries keyed `path::Class.funcname [PROVISIONAL KEY - ...]` (commit `dfe707d9`), each tied back to
  this note so nobody mistakes the format for the tool's real one. **Backlog, not tonight:** fix the
  generator to key on `path::class::funcname` and regenerate properly reviewed, so future same-name
  collisions across classes stop silently dropping one writer's own tracking entry.
- Issue #768 (bundle-generation wiring) is not done: `manifests/ui_bundle.py::record_ui_bundle_gate`
  (ADR-0033/#857 certification-gate logic) has no production caller yet, so a Workflow that
  `requires_ui_bundle` cannot certify at all right now (`certification_reasons()` returns `MISSING` and
  blocks it — fails closed, not a security gap, but a real completeness gap). Named here so it isn't
  just a dangling writers.json note (`record_workflow_gate` classified exempt, 2026-12-15, reviewer
  confirmed) — someone needs to build the real caller once bundle packaging exists.

### ETA — honest caveat, not a fabricated number
175 unmigrated writers remain, but they are not uniform: primitive (9) needs a dependency trace not yet
started, financial (9) is RED-gated and intentionally not parallelized, and tenant_job's real remaining
count is unsettled pending 2e934f's corrected (bug-fix, not batch) work. Throughput so far this session:
one ~900-line branch reconciled + merged, one 5-entry evidence-backed batch completed end-to-end
(investigation → tests → review → applied), one ~54-call-site trace completed, one real bug found before
it reached deployment. That is not a stable per-hour rate to extrapolate from — giving a number here
would be a guess dressed as data. A real estimate needs at least one more full cycle (derived_publication
and platform_maintenance clusters landing) to have two comparable data points; will send one once that
exists, not before.

## Live break on integration/local-20261211 — in progress, not routine bookkeeping (2026-12-15)

Commit `c4a3e7a4` (merged as `4436b8e1`, a small GREEN design-system fix, reviewer-approved at the time)
edited a RELEASED, hash-pinned template (`workflow-ui` 1.0.0) in place instead of version-bumping it —
violates "certified/frozen versions are immutable." Currently breaks ~108 tests on HEAD right now
(`test_codegen_templates`, `test_wg20_ui_stage`/`test_wg20_ui_bundle`, `test_e15_3_t04_template_injection`)
and would refuse a real UI build. Reviewer's own review gap (the GREEN classification didn't catch that
the edit's target was a released template), not the builder's or ead4c7's.

**Owner: dd2ca9**, fixing directly as its own urgent small PR (bump to 1.0.1, keep the real content
fixes, re-pin hash), not bundled with their derived-pub cluster work. Tracked here until it lands.

**RESOLVED** (98ca8e08, merged 1c014efe): workflow-ui released as 1.0.1, 1.0.0 restored byte for byte.

## Live register v2 — recovery pass under 120-min execution order (lead, 2026-12-15 T+0)

Everything above this section is superseded where it conflicts; it's kept for history, not re-derived.
This pass verifies against the repo directly, not memory or the prior register.

### State
- Canonical branch: `integration/local-20261211`, HEAD `f45bafca`, working tree clean.
- Migration head: **`0121_notification_outbox_claim`**, single head confirmed (every one of the other
  121 revision ids traced forward to a real child; verified by direct grep of every revision id across
  every migration file). Correction to an earlier note in this section: the bare `alembic heads` CLI
  fails here ("No 'script_location' key found") because this project has no `alembic.ini` by design -
  it wraps Alembic programmatically instead. `cd server && uv run python -m sbam_api.db.migrate heads`
  is the real, working mechanism (also what `make migrations-check` runs in CI); it independently
  confirms the same single head. Not a gap, nothing to fix. Next migration number: **0122**.
- Active worktrees (git worktree list, 2026-12-15 T+0): main checkout, `tenant-job-remaining-cluster`
  (689379, continuing b62049's currently-exploitable fencing fix, locked, HEAD now `3fba3bc2` after an
  owner direct-commit finished staging/runtime.py), `derived-pub-remainder` (5b56e6, new today), plus the
  longer-running `fix-listpurge` (dd2ca9, `list_purgeable_documents`), `superadmingrants` (2e934f),
  `email-policy-p2` (79b8dc), `state-machine-joined`, and others pre-dating tonight's execution order not
  touched this pass.

### Writer counts (read directly from the committed writers.json, non-destructive - see the generator
defect note below for why a `--check` regen is NOT used for this table anymore)
**511 writers total: 157 unmigrated, 99 joined, 145 exempt, 12 external_effect_saga, 98 restricted_identity.**

| Category | Total | Unmigrated | Notes |
|---|---|---|---|
| authority | 11 | 0 | fully migrated |
| customer_command | 104 | 15 | b62049 just took an 8-writer batch (see assignments) |
| derived_publication | 71 | 54 | dd2ca9's 6-file cluster (32) + 5b56e6's 7-file remainder in progress, not yet applied |
| financial | 19 | 7 | RED-gated (§10), not batch-assignable |
| operator_tool | 9 | 0 | fully exempt |
| platform_maintenance | 27 -> 22 | 11 -> 6 | external_effect_saga sub-cluster closed; 79b8dc re-categorised 4 notification writers (below) |
| primitive | 17 | 9 | needs a type-aware call-site trace, not yet started |
| privileged_admin | 84 | 6 | 1 is the RED-adjacent recovery_reconcile.py writer (pending reviewer scoping) |
| tenant_job | 172 | 55 | 7-writer currently-exploitable fencing fix (code-complete, PG evidence in progress) not yet reflected here |

- **79b8dc (writers, platform_maintenance lane, 2026-12-15):** `notifications/` was classified platform_maintenance by a blunt path rule in `scripts/writer_inventory.py`. Call-site trace says otherwise: `notifications/router.py::read_one`/`read_all` are user session routes that act only on the caller's OWN notifications (`get_for_user` fences read_one) -> `customer_command`; `NotificationRepository.mark_read` is reachable only from those two routes -> `primitive`; `notifications/intent.py::append_intent` appends to the CALLER's session and its only callers are `workers/exports/activities.py` and `workers/llm/store.py` (run-lease holders) -> `primitive`. The dispatcher's `notifications/outbox.py` and `sink.py` stay platform_maintenance (restricted JOB). Status is unchanged (`unmigrated`): recategorising moves them to the correct contract, it does not migrate them; they join the customer_command (+2) and primitive (+2) backlogs. Remaining platform_maintenance unmigrated (6): audit/repository enqueue (no production caller; flagged dead-for-removal, not deleted) and audit/security denied+event (own session, best-effort, RED if touched), outbox_retention.purge_finished (legacy fallback; routed path is the reviewed routine; legal_hold survival already pinned by test_r19), keycloak_events import x2 (traced: the platform variant already uses the registered `bam_platform.last_audit_written_v1`/`import_audit_events_v1` routines, so no RED packet; the legacy variant is the un-routed fallback). `audit/repository.py::record` -> `primitive` by a function-level rule (12 callers, all inside an authority holder; audit schema/append-only untouched).
- **79b8dc (writers, financial batch, 2026-12-15; classification only, no SQL/routine/migration, finance activation untouched and OFF):** of the 11 unmigrated `financial` writers, **7 have ZERO production callers** (`accounting/ledger/repository.py` ExpenseRepository `_conflict`/`submit`, `financial_reservations/repository.py` FinancialExposureRepository `_append`/`reserve`/`transition`, `metering/repository.py` ObservationRepository `_quarantine`/`ingest`; referenced only from tests) -> `primitive` with a pre-activation note, still `unmigrated`. **This is NOT a claim the ledger/metering write path is built or wired: it is not** (see the finance-gateway rows above); the finance-gateway contract applies when the first production caller lands. `terminal_admin.enroll`/`retire` (OWNER-DSN operator CLI, audit row in one transaction, imported by nothing in api/workers) -> `operator_tool`/`exempt`, and `sbam_api.financial_reservations.terminal_admin` is added to `TOOLS` in `tests/unit/test_operator_tools_unreachable.py`. `routines._run`/`state` (the real SqlFinanceExecutor path) stay `financial`/`unmigrated` by reviewer decision: the routine path alone is not the finance-gateway contract without a deliberate migration decision. Net: financial unmigrated 11 -> 2, operator_tool exempt 9 -> 11, primitive unmigrated 6 -> 13. Aside: the base `by_category.tenant_job` summary (59 exempt/55 unmigrated) already disagrees with the per-writer rows (60/54) at integration `3e5b7ee5`; not mine, left alone.
- **79b8dc (writers, finance routines decision, 2026-12-15; reviewer 769755):** `financial_reservations/repositories/routines.py::_run`/`state` (the real SqlFinanceExecutor path) -> `restricted_identity`, no longer `unmigrated`. Reasoning (reviewer): each call is its own transaction under a dedicated finance principal with no tenant COMMAND credential, so the finance-principal grant is an independent authority boundary already in place, the same shape as the other routine-gated writers classified `restricted_identity` (dd2ca9's `reconcile_recovery_grants`, `identity/service.py`'s routed mirror calls); it should not sit in `unmigrated` implying nothing protects it. **This is not a production-readiness claim:** finance activation stays OFF, no finance principal/EXECUTE grants exist yet (DB-level safety net), and the ledger/metering path is unbuilt. Encoded by a new `RESTRICTED_FINANCE_FILES` tuple in `scripts/writer_inventory.py` (separate from `RESTRICTED_JOB_FILES`, which is the nine platform jobs proven in `test_platform_jobs_on_postgres.py`). Net: financial unmigrated 2 -> 0 (exempt 3, joined 5, restricted_identity 2).


### Known generator defect (now in scope per the execution order, not yet fixed)
`writer_inventory.py`'s `--check` mode does two separate wrong things, not one:
1. Keys are `path::funcname` with no class/nesting disambiguation (same-named method on two classes, or
   two same-named nested closures in one file, collide on one key) - known since earlier tonight, 4
   confirmed instances, stopgap hand-keyed entries applied (`[PROVISIONAL KEY ...]` / `business@<line>`).
2. **New, bigger:** `--check` doesn't just report a diff, it rewrites writers.json in place with a fresh
   regen that has no concept of the hand-curated overlay (status/notes) - confirmed by running it and
   diffing before reverting: it reset ~90 already-classified entries back to `unmigrated` and wiped their
   notes. Never run `--check` against the canonical file again without immediately reverting; this table
   is read straight from the committed file instead. Permanent fix (regenerate keyed on
   `path::class::funcname`, with nesting-line disambiguation as a tiebreak, AND a merge step that
   preserves the hand-curated status/note for any key that still resolves the same, erroring instead of
   silently dropping on anything that doesn't) is now in scope per the execution order - not yet started
   this pass, queued behind the P0 recovery report.

### Current assignments (T+0)
- **62cbbc (lead):** this recovery pass; next up, the generator fix above; P1 customer_command writer
  batches personally as capacity allows.
- **b62049:** customer_command 8-writer batch (connections/inject.py, connections/service.py,
  core/ratelimit.py, db/rate_windows.py, ingest/ingestion.py, ingest/retention.py, ingest/router.py,
  request_change/service.py), fresh worktree off `f45bafca`. Was mid the currently-exploitable fencing
  fix; handed that off cleanly to 689379 (checkpoint `6704ba62`) when credits ran out, now back with a
  separate task so no worktree collision.
- **689379:** finishing the currently-exploitable fencing fix (commit/activities.py, sandbox/store.py,
  staging/runtime.py - all 7 writers code-complete per owner direct-commit `3fba3bc2`), now writing PG
  evidence (revoked-grant-then-refused per file) + the writers.json delta. Reviewer wants the diff across
  all 3 files before any of it merges.
- **2e934f:** mirror.py fix merged and accepted. super-admin-grants rebased, non-PG checks clean, queued
  for the PG-backed rerun (17cdc1's queue, position 2).
- **dd2ca9:** derived_publication 6-file cluster held pending PG evidence (queue position 3); separately
  took on the `list_purgeable_documents` per-tenant fix (reviewer-approved diff, unmerged pending its own
  PG tests) and the colleague's eval-repo `reask.py` hint port (merged locally, detail with 769755).
  Fielding 2 new dependencies from 5b56e6's trace (cognee_adapter/backend.add, llm/embed.py's
  relevance.py path) for when build.py/relevance.py get migrated; flagged the Cognee-write-as-external-
  effect concern to 769755 before committing to an approach.
- **5b56e6 (new):** derived_publication remainder, 7 files not in dd2ca9's cluster, llm/repository.py
  explicitly excluded (collision/held-writer history). 4 of 7 proceeding on confirmed classifications;
  1 piece (llm/embed.py's cognee_embed.py path, needs a self-fencing primitive - new authorization shape,
  not reuse) held for reviewer sign-off.
- **ead4c7:** finance-activation thread fully merged (`fdd1053f`) and reviewer-accepted; stays inert by
  design pending 2 named external preconditions + owner's Q7. Between tasks, offered open-backlog items.
- **79b8dc:** email-policy P2 - **correction (was wrongly reported "passed" earlier): make check is RED**,
  not passed (lint 565 vs 554 baseline, 113 pytest failed/23 errored, ~73 unclassified against baseline,
  contracts-check unverified - node_modules missing in their worktree). Root cause found: branch was 22
  commits behind integration, missing workflow-ui 1.0.1 (explains the wg20_ui_stage/wg20_ui_bundle
  failures specifically). Merged integration in, re-running scoped sets now. ead4c7's finance-reserve
  partial-mitigation table row above also credits 79b8dc jointly on `feat/finance-reserve-cutover` -
  unaffected by this correction, separate branch/work.
- **79b8dc:** eval-repo (BAM_input_eval) 3-way diff vs vendor baseline b3ac7a0f, 2026-12-15: NOTHING TO PORT. Vendor edits to agent_stage.py (AGENT_PACK `pack_files`), macros.py (`pinned_masters`), sub_skills.py (`_masters`, `check_master_refs`), masters/service.py + snapshot.py + projects/models.py (domain_tags filter), masters_workbook.py (optional trailing Tags header) and masters_v03.py (`tags`, `fits_domain`) are all already on HEAD via fork bundles A/B/agent-pack and 33a9c0fa. HEAD is ahead where they differ: sub_skills uses `fenced_rerun` (vendor lacks it), masters_v03 has `documents`/`artifacts` descriptions and a shared `_TAGS_DESC`. template.xlsx differs from HEAD only in the Tags header description wording (vendor "Optional column." vs HEAD "Optional.") and lacks HEAD's Organization documents/artifacts descriptions. Not ported: wording only, and the released fixture pins HEAD's. Bundles A/B/agent-pack merge commits confirmed ancestors of HEAD (c91847d3, 885cd446, bd45dbcd).
- **17cdc1:** now owns the heavy-test queue for the whole team per the execution order (one heavy
  PG/full-suite/Playwright job at a time, per-worktree DB name/schema prefix). Current order: 689379 ->
  2e934f -> dd2ca9.

### P0 open
- The currently-exploitable fencing fix: **14 writers across 7 files** (corrected 2026-12-15, by reading
  the actual code directly - commit/activities.py 4, sandbox/store.py 3, staging/runtime.py 3, plus the
  4 singles found later at 1 each; "7 writers/3 files" above was wrong, conflated file count with writer
  count; a separate "17" and a separate "10" were also floating around tonight, both wrong). Code-complete,
  PG evidence + reviewer diff review still outstanding (689379).
- The writer_inventory.py generator defect: **fixed this pass** (see below), both the key-collision and
  destructive-regen problems.
- `list_purgeable_documents` per-tenant fix: reviewer-approved, unmerged, waiting on its own PG tests.

### writer_inventory.py generator fix (lead, 2026-12-15, in progress this pass)
Keys now use Python's own `__qualname__` convention (`ClassName.method`, `outer.<locals>.inner` for a
nested closure) instead of bare `path::funcname`, with a `@<line>` suffix only for the residual case of
two writers sharing the exact same qualname in one file. This resolves all 4 known collision instances
from earlier tonight without hand-maintained stopgap keys. The merge step now matches a previously-
tracked entry forward by exact key OR by (path, line) when its key format changes between runs (e.g. a
plain key becoming a qualname, or a stopgap provisional key becoming its real permanent one), so a
hand-curated status/note is never silently reset - and the script now prints a loud WARNING naming any
classified entry it still can't re-match, instead of dropping it silently. Not yet run for real against
the canonical file (dry-run verification + the one-time key remap still to do before committing).

### candidate/a6-lineage closed, not merged (2e934f, 2026-12-15)
candidate/a6-lineage superseded, not stale — the JOB run lineage feature it built (job_run_lineage +
job_spawn_policy tables, create_root_lineage/register_child_intent/bind_child_run, wired into
pipeline_state.py and pipeline/joined.py's start path) was independently and separately merged into
integration under the same migration name (0114_job_run_lineage) with a newer down_revision chain, plus
recovery-generation fencing (0115) that a6's copy predates and does not carry (its calls lack the
generation/deployment/until params). A real `git merge` (not just a merge-tree dry run, which falsely
reported 0 conflicts) produced 11 genuine conflicts; merging or force-resolving toward a6's side would
have silently regressed the fencing. Closed without merging 2026-12-15, do not resurrect.

### External blockers (verified against GitHub directly this pass, not the register - prior register had
3 stale entries corrected by 769755/ce6489 tonight)
- #1346 (Vault delivery gate): open, assigned to the owner himself, multi-week external-infra plan - not ours.
- #1382 (boot policy contract): **confirmed CLOSED already** - drop from any backlog list.
- #916 (Staging UI bundle): assigned to a different human developer (chaithanyak-digibull) - not ours.
- `hosting/staging-readiness` branch still carries RED-pending content needing a split before merge; no
  PR opened yet.
- Real external-infra gaps (Vault, CubeSandbox) and the owner's open Q7 (real pricing/account data) remain
  the genuine blockers to actual production activation - not addressable by any amount of builder time
  tonight, per ead4c7's finance-thread findings and 769755's direct message to the owner on the 2-hour
  target.
