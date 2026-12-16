# Changelog

**Snapshot:** 2026-12-17 01:11 IST; supplied Git bundle `refs/remotes/origin/dev` at `8cbaeb8740ce160bda086dd5db6b4a6e02d755d0`. Official repository intended: `solutionsDigibull/BAM`; the bundle does not encode remote URLs, so this association is based on the supplied checkout and matching official PR history. **Baseline:** local `dev` at `96dd5cc5` (Dec 2 engineering audit), chosen to capture the December redesign. Older architecture is summarized from historical context, not an exhaustive inception-to-date audit.

**Evidence scope:** uploaded changelog, Git history and tree, selected ADRs/security/release documents, retrieved ChatGPT thread excerpts. 142 first-parent entries, 574 reachable commits in the baseline-to-tip range, 2,068 changed files (234,933 insertions, 7,292 deletions). These are inventory counts, not counts of individually reviewed patches. No tests were executed for this document. No live deployment or GitHub write was performed.

## Unreleased

### 1. Executive summary

BAM evolved from a modular application with shared database access, portal-specific identity flows and durable worker orchestration toward explicit tenant, session, command and run authority. The intent was to improve isolation and correctness without replacing PostgreSQL, Keycloak, Temporal or the existing application with a new microservice system. The reconciliation also consolidated divergent development work, repaired product defects and improved deployment, sandbox, CI and resource management. Recent work adds reversible PII and secret masking before knowledge reaches Cognee or LLM prompts, backed by encrypted tenant-scoped vault entries. The original changelog is strong on individual refactors but weak on the foundational before/after story and activation boundaries.

### 2. Baseline and target architecture

| Area | Earlier system / problem | Direction and implementation status |
|---|---|---|
| Application | Next.js/Refine frontend, Python API and six workers; existing modular architecture | Retain modular application and typed contracts; extract services selectively, not a wholesale microservice rewrite. |
| Data | Shared application DB role and caller-supplied tenant context; RLS foundations not consistently used | PostgreSQL remains authoritative for BAM; fixed-login tenant routing, FORCE RLS, scoped keys, least privilege and joined transactions. Dedicated tenant cells are a future placement option, not proven current deployment. |
| Identity | Keycloak realm plus application identity projection; multiple portal/organization choices and inconsistent session behavior | Retain Keycloak; BAM controls application membership, roles, workspace context and session authority. Separate identity-provider and application state, reconcile explicitly. |
| Workflow | Temporal activities could write business data using legacy authority | Durable orchestration retained; fence business writes with live run authority and idempotent commands. |
| Persistence | Concerns about browser-local state and fragmented ownership | Server-authoritative approvals, drafts, chats and inputs are design requirements; audit each feature before claiming persistence complete. |
| External stores | Keycloak, Temporal, Cognee, OpenBao and object storage have different ownership | Preserve separate service stores; BAM owns application authority and references. Do not treat derived graph/object storage as authorization authority. |
| Hosting | Local Compose and server-specific runtime changes | Reproducible deployment, Caddy edge, private service boundaries, recoverable secrets, portable sandbox and immutable release provenance. |

Target logical flow: browser → Caddy → Next.js BFF → BAM API → PostgreSQL; Keycloak supplies identity; Temporal coordinates six workers; Bifrost handles LLM calls; tusd/storage/ClamAV handle uploads; Cognee provides derived knowledge; OpenBao manages secrets; CubeSandbox isolates execution. This is a logical architecture, not a verified current network diagram.

### 3. Architecture decisions and change ledger

#### 3.1 Database, tenant placement and authority

- **Before:** Shared runtime login and caller-set tenant ID made isolation dependent on correct application behavior. RLS existed but was not reliably the running boundary. The user initially considered separate tenant databases and a clean reset.
- **Why:** Prevent cross-tenant/project access, keep identity/session/financial decisions transactional, avoid unnecessary distributed transactions and preserve migration compatibility.
- **Decision:** Co-locate BAM authority in PostgreSQL, use fixed tenant login and RLS with explicit grants, and allow dedicated placement later. Do not infer one physical database per tenant from the isolation requirement. A destructive reset was not established as necessary.
- **Changes:** Historical thread checkpoints report D07 at 0086, metering/pricing/expense at 0087–0089, composite lineage in 0090–0091 (39 project tables and 44 parent references reported), sessions at 0092. The migration files are present; the historical table counts have not been independently recomputed. The supplied changelog confirms the 0090 lineage consequences and 0107 correction: code attempts must reference scoped sub-skill manifests, not workflow manifests. Upgrade checks orphans; downgrade restores the previous FK without validating new rows.
- **Authority:** Fixed-login API path, per-table grants, private authority, joined command executor and policy catalog were reported in earlier milestone work. Foundation availability does not prove every route is wired. Legacy DML grants from 0068 remain until `revoke_legacy_runtime`; a plain migration is not sufficient to enforce the target boundary.
- **Migration lineage:** 0106 JOB foundation; 0107 manifest FK; 0108 knowledge verification; 0120 tenant email policy; 0121 notification outbox (PR history); 0122 merge of upstream and integration heads; 0123 super-admin grants. See the migration inventory below for the intervening revisions.
- **Remaining:** Populated 0115→0123 migration, previous-image compatibility, actual tenant placement/provisioning, runtime grants, cross-tenant browser and worker acceptance. No live migration or purge authorized by this document.

#### 3.2 Authentication, workspace, sessions and RBAC

- **Before:** Separate Admin/FDE entry points, duplicate organization selection, repeated sign-in, and reports of FDE credentials landing in the admin portal after logout. Application and Keycloak identities could diverge; invitation and OTP flows had gaps.
- **Why:** Prevent role confusion, tenant ambiguity, stale sessions and privilege escalation; simplify the login UX while preserving secure identity-provider authentication.
- **Desired UX:** One login surface with inline portal/workspace choices; Admin authenticates only authorized admin roles, FDE only authorized FDE roles. No cross-portal switch in Admin. A neutral entry page is not evidence that this exact UX has shipped. Keycloak's username/password/MFA flow remains documented; eliminating every redirect or second credential prompt is not established.
- **Changes:** DIG-8/#1540 and ADR 0053 remove duplicate organization selection from portal requests; one application workspace picker. #1568 enables selection by default and provisions a signed context key; missing configuration fails closed. #1561 carries a validated username hint and explains continuation; #1565 documents role-allowlist reachability. Earlier AUTH-02 text describes picker-off behavior and must be dated/superseded, not treated as current default.
- **Invitations:** DIG-40/#1545 replaces the old invite action with a server invitation lifecycle (pending/accepted/expired/revoked, resend/revoke). #1564/#1567 repair verified-email claim reconciliation on existing realms. Invitation-only onboarding, no self-registration, email OTP and domain eligibility were design goals; production SMTP and custom OTP integration are not proven.
- **Sessions:** Historical work includes server session limits, inactivity/absolute lifetime, logout-all, expiry warning and privileged step-up. Reconciliation corrects false logout-all success; 7h59m boundary coverage is a test addition, not a new lifetime policy. NextAuth cookies, token refresh, `acr` step-up and provider logout require end-to-end verification.
- **Super-admin:** ADR 0049/0123 adds explicit subject grants; empty by default, so operators must be provisioned intentionally. Notifications allow any authenticated customer on the joined path. Holder-bound private data links were reported in earlier milestones; verify route coverage.
- **Email-domain policy:** P1–P3 restrict invitation/membership activation, platform denylist precedes tenant rules, draft preview warns of lockout. Production routed preview is still unavailable per release report; direct/dev success does not close that gap. SMTP status requires ingest-worker evidence, not API-local credentials.
- **Acceptance:** Real browser dual-role login, workspace switching, logout and re-login, expired sessions, invites, OTP and tenant separation remain distinct from unit/API tests.

#### 3.3 Command, worker and run authority

- **Before:** Legacy writes and separate transactions could bypass central authorization or outlive the run that authorized them.
- **Why:** Bind business writes to tenant/project and live run, avoid stale/retried worker effects and make sensitive operations auditable.
- **Changes:** Joined commands and run fencing; 0106 introduces `job_run_grants`, `job_operations` and job SQL routines. At the foundation checkpoint the runtime/interceptor/revocation writers and PG coverage were absent. Later reconciliation adds fencing to knowledge verification, judge records, purge rounds, document downloads and Cognee writes. These later paths do not establish universal JOB activation. Nested purge requests explicitly open tenant scope (PR #1556 history, `89bf955`).
- **Writer inventory:** Release reports 557 entries: 102 joined, 207 exempt, 201 restricted identity, 12 external-effect saga, 35 unmigrated. The latter include 24 tenant-job, eight finance primitives, two legacy notification commands and one derived-publication closure. Classifications are not equivalent to security proof; verify exceptions and runtime flags.
- **Retention:** Existing daily ingest purge remains active by design; HTTP user erasure is unbuilt (CLI only). Do not conflate retention purge with user erasure or broad destructive lifecycle activation.

#### 3.4 Metering, accounting, privacy and LLM gateway

- **Before/problem:** Need consistent attribution, pricing, expenses, reservation/exposure and private financial authority rather than scattered accounting writes and potentially inaccurate cost limits.
- **Direction:** Keep Bifrost as LLM gateway; scope attribution by tenant/project/user/run/attempt, maintain private financial primitives, and use explicit activation gates. Earlier migration milestones 0087–0089 were reported; exact schema and financial transaction semantics need source review.
- **Changes evidenced by changelog:** Shared attribution serialization and dialect insert helpers; project-scoped LLM repository predicate; regression for private financial exposure; shared Bifrost registry client; shared-budget test clock pinned.
- **Open:** Finance activation remains owner-gated; long-running LLM lease renewal deferred; possible accounting failure after billed call remains unconfirmed. Do not claim billing completeness or substitute Claude subscription-backed terminal workers for Bifrost: that was a separate feasibility discussion, not an implemented BAM architecture change.

#### 3.5 Product workflow, knowledge, SOW and generation

- **Before/problem:** Stale source approvals, missing clarification continuity, incomplete evaluation totals, empty-input crashes, concurrent writes and upload/scan retry failures.
- **Changes:** SOW approval refuses deleted grounding sources; UI lists up to 50 changed sources and warns; clarification answers survive regenerate. Knowledge verification API stores up to five QA pairs (0108/#1487); relevance evidence uses best matching block; Cognee source removal has a real-backend test reported in release notes. Fork evaluation also identified domain-tag masters, pinned masters and prose chunking as candidates; adoption is not proven here. PII masking was not adopted per thread report.
- **Correctness:** Latest eval per sub-skill uses partitioned ranking rather than a tenant-wide capped window; empty SOW chunks and empty macro regeneration no longer crash; macro error writes avoid optimistic-lock collisions; pipeline start uses `FOR NO KEY UPDATE` to avoid FK lock conflict (#1544); note limits serialize concurrent writes; master scan retries choose newest accepted audit row; connection URLs reject recognized pasted secrets.
- **UI:** Admin audit replaces browser-only activity history (DIG-41/#1542); invitation management and domain policy preview are server-backed. Upload dialog has a real labelled file input; stack smoke requires byte-for-byte retrieval. Browser upload URLs cannot point at loopback in deployed environments (DIG-5).
- **Open:** Seed SQL NOT NULL re-ask gap; registry disable reconciliation and stuck commit status; connection probe stale-config race and encoding error; generic rule lifecycle bypass is a product-policy question. Generation quality, persistence of all user inputs, and full workflow acceptance remain unverified.

#### 3.6 Performance, reliability and maintainability

- **Before/problem:** Blocking synchronous DB/file/CPU work in async handlers/activities; per-call HTTP/S3 client creation; unawaited cancellation; duplicated scheduling, audit, storage and workflow completion logic.
- **Changes:** Thread offload in API and workers (knowledge bundle, test generation, AST gate, ingestion, Cognee); reusable clients per app/process/event loop as appropriate; storage backend caching; cancellation propagation and shutdown awaiting; common schedule builders, build failure audit, tar reader, ingest stage helpers and run mirror/notify for six workflows. Preserve hardened tar reader separately. Dead helpers removed without intentionally changing behavior.
- **Other:** Caddy compression for Keycloak host; `make map` and module docstrings; dependency shim meteorjson replaces vulnerable orjson; filelock audit exception removed. Temporary shim maintenance ends 2027-05-31 according to supplied changelog.
- **Evidence limits:** Offline benchmarks measure construction or blocking patterns, not whole-system speedups. Relevant unit/replay counts are retained in the original changelog; do not sum overlapping test suites. SQLite-only API responsiveness checks are not PG acceptance.

#### 3.7 Deployment, PostgreSQL capacity and secrets

- **Before/problem:** Compose non-Swarm secrets ignored per-secret ownership, Postgres privilege drop lost supplementary groups, connection pools were implicit, and server-only edits diverged from Git.
- **Changes:** Root-owned group-readable secrets (0440, group 10100 default), service `group_add`, checks/lint, Postgres TLS preparation in owned tmpfs before privilege drop (#1496 history). Explicit 320 max connections and five reserved, role caps, Keycloak/Temporal ceilings, worker-specific pool settings and `make pg-budget`. Temporal role remains uncapped pending measurement. Corrected budget scenarios A/B/C to 228/254/194; this is arithmetic, not observed live load.
- **Hosting history:** Debian office host, remote edge/VPN access and Compose deployment. Local archive `BAM-integration-local-20261211-36b695c6.zip` was transferred for test hosting. Dec 15 report: 20 healthy containers, 0121/117 tables and dependency readiness; Dec 16 reports still identify browser and execution gaps. These describe a different artifact from merged 0123; do not infer deployment of the latest dev commit.
- **Open:** Exact running image provenance, full release rehearsal, SMTP/provider keys, restart/reboot persistence, live pool peaks, backup restore and rollback. Keep secrets out of evidence.

#### 3.8 CubeSandbox, CI and shared host capacity

- **Before/problem:** Server-only sandbox changes, isolated execution and recovery needs, and competing CI/application/VM resource consumption.
- **Changes:** ADRs 0055–0057: shared sandbox gateway with hashed tokens, per-run egress evidence, template channels, portable release installer/manifest, reboot recovery, restic and metrics. ADR 0058: ephemeral KVM CI runner per job, read-only golden image, egress restrictions and privileged helper. Seven jobs can select self-hosted profiles only with `CI_SELF_HOSTED=true` and non-fork runs; remaining jobs stay hosted. ADR 0059: HostCap shared leases/floors and shadow-first capacity governance.
- **Why:** Isolate untrusted work, prevent cross-job persistence, avoid oversubscribing host RAM and improve reproducibility without coupling BAM to a single host.
- **Open:** CI routing remains disabled in supplied changelog; confirm org runner group and fork approval. Full HostCap adoption, concurrent BAM/CI/sandbox load, second-node scheduling, recovery and security acceptance not established. Earlier performance reports are historical prototypes, not current release benchmarks. User subsequently deferred CI redesign in favor of hosting.

#### 3.9 Reconciliation, testing and documentation

- **Before/problem:** Multiple worktrees, server-only changes, duplicate docs and incomplete provenance risked losing unfinished work and reintroducing old defects.
- **Changes:** Canonical local checkout `/home/Fool/Arch - Work/BAM`, protected `.workspace/`, workspace audit/reap and engineering metadata/component registers. Preserve unfinished work and reconcile through official `solutionsDigibull/BAM`, not merely a fork. PR #1556 merges integration history into dev; #1494/#1499 repair lineage fixtures and runtime-role race tests; real-stack upload smoke and PG security checks strengthen evidence.
- **Documentation decision:** User requested compact industry-standard docs, update existing records in place, consolidate release/testing evidence, remove duplicate and obsolete agent rules. Existing metadata and governance tooling is implementation history, not proof that the later documentation reset was completed. Review before deleting anything; keep meaningful ADRs and evidence references.
- **Outside product scope:** Imbo roles and shared Claude profiles are development tooling; do not record them as BAM runtime features unless committed integration is demonstrated. Hyprland/desktop infrastructure is separate.

### 4. Reconciliation and verification checkpoints

| Evidence | Result / limitation |
|---|---|
| Historical integration `19ddacba` | 14,582 server tests passed (thread report; not latest). |
| PR #1556 | The bundle records squash commit `3784e453` on Dec 16 at 20:51 IST. The supplied changelog's Dec 15 date describes reconciliation/release label, not actual merge date. |
| Hashes | Uploaded changelog names `9fee3391`; release report names pushed `05197c33`; PR names `23c23fb6` for a final rerun. They are integration checkpoints, not the official squash SHA `3784e453`. |
| Backend | PR reports 16,023 passed, 878 skipped, one xfailed at `e201f373`; final-hash rerun owed in PR description. |
| RBAC | PR reports 1,735/1,735 at its stated final hash. |
| PostgreSQL | 1,072 passed, one conditional skip at `f9c5b975`; not final-hash proof. |
| Client | PR reports 1,566/1,568; release manifest reports different counts. Preserve run identity; known SF-13/invitation failures and transient timeout are not silently green. |
| Build / CI | Client build reported clean. PR documents CI fixes and pre-existing strict mypy backlog (444 errors in 94 test files). Full current Actions conclusion not independently inspected. |
| Migration | 0123 single head reported; populated upgrade and previous-image compatibility unverified. |
| Hosted test | 0121 readiness and targeted tests reported in threads; no production acceptance or latest-commit deployment proof. |

### 5. Changelog coverage audit

| Topic | Coverage in supplied changelog | Required correction |
|---|---|---|
| Database redesign | Partial | Explain original shared-role model, fixed-login/RLS, placement decision, migration history and activation gates. |
| Identity/session/UI | Partial | Add original portal defects, desired UX vs actual flow, session and OTP lifecycle, workspace default chronology. |
| Authority/security | Partial | Explain joined command/private/JOB boundaries, legacy revocation and writer classification. |
| Finance/privacy | Thin | Add architecture rationale and deferred activation; verify exact migrations and route coverage. |
| Knowledge/SOW/build | Substantial but incomplete | Add relevance/source-removal changes and fork adoption disposition; distinguish requirements from implementation. |
| Performance/refactors | Strong | Retain concise technical entries; remove agent survey narration from maintained history. |
| CI/sandbox/deploy | Substantial | Add earlier topology, server reconciliation, artifact identity and acceptance boundaries. |
| Release/test evidence | Fragmented | Link release report and immutable run evidence; reconcile conflicting hashes/counts. |
| Documentation reset | Missing as completed work | Record requirement only until actual diff proves completion. |

### 6. Additional changes recovered from Git history (missing or under-described)

#### Identity and provisioning
- Earlier email onboarding depended on less durable identity synchronization. #1331 builds and verifies the Keycloak Email OTP provider; #1338/#1339/#1375 add privileged approval and bound provisioning operations; #1380/#1385 reconcile operation-owned silent provisioning and invitation checkpoints; #1388 gates login on durable membership activation; #1395 establishes tenant-first lock order; #1397 protects provisioning ownership attributes. These are merged changes, not proof that hosted SMTP or OTP is configured.
- ADR 0060 supersedes only the no-`acr` item of ADR 0045: password assurance 1, completed second factor 2; no static elevation. Refresh preserves assurance and authentication time. #1347 preserves signed assurance and adds step-up. ADR 0053 specifies FDE idle/absolute 30 min/12 h, admin 10 min/8 h, internal super-admin 5 min/4 h; access-token caps 5/2/2 min and freshness 5/2/2 min respectively. These are policy targets; ADR 0053 itself still labels runtime foundation/rollout pending.
- Central identity storage (0085) separates issuer/subject mapping, global principal epochs, tenant bindings, session families and global security operations. No automatic email-based account merge; stale captured epochs are not authority. Keycloak retains credentials and IdP sessions. See `docs/security/central-authority-storage.md`.
- #1488 lands central-authority integration; #1503 repairs legacy runtime role boundary, lease routine drift and column-level INSERT gap. #1568 enables workspace selection by default; #1577 is the actual upstream landing of the hardening mapper fix (#1564).

#### Product workflow and generation
- #1317 replaces single-pass SOW generation with staged grounded generation and readable export; #1431/#1434/#1435 record verification and disclose partial verification to FDEs. #1489/#1490 add scope-change revert to approved SOW; #1482/#1485/#1486 reconcile ingestion approval/archive, context sync/approval and readiness naming. Preserve immutable approved versions rather than silently editing them.
- #1456 introduces agent package mode (template 1.1.0, package rules and limited DB role); #1458 adds agent stage, correction, diagnosis and review; #1457 derives test input structure before test-data generation; #1452 records contract/schema evidence for certification; #1460 adds schema-review contracts (first step, not completed reviewer). #1459 compiles staging UI in a network-less container; #1453 passes MCP session headers through the proxy. Existing certified workflow and sandbox gates remain the baseline.
- #1432 isolates risky document parsers in child processes; #1429 prevents purging documents used by frozen workflows; #1426 makes ingest activities idempotent. #1392 atomically claims grader jobs. #1422 enforces tenant-consistent project membership. These changes address isolation, retry safety and immutable lineage rather than cosmetic cleanup.
- #1373 adds Masters rules lifecycle/review/settings/UI and samples; #1472 clarifies tool counts and uncategorized tools; #1468 requires rule fields; #1474 detects look-alike IDs; #1476 repairs workbook dictionary; #1480 prevents unchanged exports being treated as updates. #1462 follows backend progress in workbench; #1464 adds graph fit/pan/zoom. #1258 removes SRIM defaults/token caps UI but retains backend; #1257 browser-only activity is superseded by #1543 server audit.

#### Claude execution: implemented exception versus future architecture
Before: all model calls through Bifrost aliases (ADRs 0015/0018). Why: local development/pilots need to exercise complete workflows without provider API keys. ADR 0052 (still marked Proposed) and commits `d7fd06f3`, `bb587fb7` implement an optional sidecar overlay, off by default, not for CI/deployment. Selected `LLM_CLI_ALIASES` go through `/v1/ask` with schema checks, re-asks, nominal metering and traces; agent package generation uses `/v1/generate` outside token budgets; Cognee chat uses a gateway outside BAM metering while embeddings remain Bifrost. Calls serialize; scoped tools, isolated job directories and self-test mitigate but do not prove credential isolation. Empty aliases restore Bifrost. The later per-user persistent subscription runtime, capacity manager and reauthentication design from ChatGPT is a proposal, not this implementation or evidence of production permission.

#### Hosting, recovery and CI
- #1407 explicitly retires Jenkins proposal in favor of GitHub Actions. #1401 packages OpenBao host service with fail-closed readiness; #1389 coordinates bounded boot activation; #1348 protects runtime secret publication; #1345 validates coherent bundles; #1382 validates immutable boot policy; #1329 requires trusted restore smoke checks and valid recovery windows; #1327 checks service health; #1359 encodes database URL passwords. #1403/#1414/#1418/#1421 constrain reader identity, cgroups, mounts, owned execution/cleanup and pinned Compose plans. These precede the shared sandbox/CI work already described above.
- JOB authority is no longer accurately described as only the 0106 foundation: 0111/0114/0115 add tenant scope, run lineage and system recovery scopes; 0117 adds recovery reconciler migration. `docs/security/integration-status.md` reports child register/bind wiring and system grants, and deterministic dispatch race repair `83c8839a` (13/13 reruns). Recovery and universal writer coverage remain separate acceptance questions.
- Finance and ConsumerInbox are explicitly pre-activation in the release report; eight finance writers have zero production callers. Email-domain policy impact preview works on direct/dev path; routed path returns 503 because no preview routine exists. HTTP erasure is not built; audited CLI only. These distinctions are mandatory in release claims.

### 7. Migration inventory (source filenames at pinned tip)

The numeric prefix is not a unique revision ID: parallel 0084, 0095, 0096 and 0108 files exist. Use Alembic revision/down_revision values, not filename sorting, for execution.

- `0084_project_tenant_root.py`
- `0084_sow_verification.py`
- `0085_customer_session_authority.py`
- `0086_object_source_scope.py`
- `0087_metering_ingress_persist_physical_usage_identities_and_.py`
- `0088_price_catalog.py`
- `0089_actual_expenses.py`
- `0090_scope_lineage_not_valid.py`
- `0091_scope_lineage_validate.py`
- `0092_user_sessions.py`
- `0093_accounting_inbox.py`
- `0094_financial_reservations.py`
- `0095_llm_admission_foundation.py`
- `0095_merge_sow_verification.py`
- `0096_remove_guc_rls_policy.py`
- `0096_terminal_finance_resolution.py`
- `0097_workspace_memberships.py`
- `0099_derivative_lineage.py`
- `0100_membership_invitations.py`
- `0101_audit_platform_idempotency.py`
- `0102_revoke_core_delete.py`
- `0103_email_outbox_retention.py`
- `0104_central_authority_cutover.py`
- `0105_auth_invalidation_horizon.py`
- `0106_job_run_authority.py`
- `0107_code_attempt_manifest_fk.py`
- `0108_account_sessions.py`
- `0108_knowledge_verification.py`
- `0109_platform_operations.py`
- `0110_email_account_approval.py`
- `0111_job_grant_tenant_scope.py`
- `0112_assistant_thread_lineage.py`
- `0113_embedding_cache_scope.py`
- `0114_job_run_lineage.py`
- `0115_job_recovery_system_scopes.py`
- `0117_job_recovery_reconciler.py`
- `0119_project_domain_tags.py`
- `0120_tenant_email_policy.py`
- `0121_notification_outbox_claim.py`
- `0122_merge_dev_reconciliation.py`
- `0123_super_admin_grants.py`

### 8. Commit coverage index

All 142 first-parent entries between the Dec 2 baseline and pinned Dec 17 tip are listed below, including changes omitted from the uploaded changelog. The squash reconciliation contains additional internal history; this index is not a claim that each internal patch was individually reviewed.

- b88df5d7 chore(deps): semver 3.1.0 -> 3.1.3 for CVE-2026-140095 (#1335) (#1336)
- 72dcdd15 [Admin] Activity: the wireframe's browser-only edit log (#1257)
- 7d36dec6 [Admin] Remove the SRIM defaults and Token caps pages (backend kept) (#1258)
- e44ae846 [SOW] Staged, grounded SOW generation with readable export (#1317)
- f0aefecc [E15.3] Isolate regression clocks, tracing fixtures and clean-worktree collection (#1342)
- 94f50bb2 [E-auth] Build and verify the Keycloak Email OTP provider (#1331)
- 4178a9a9 fix(identity): preserve database grants across login sessions (#1340) (#1344)
- 0fbdb266 [Audit A-06] RLS part B: tenant binding and platform scope at the remaining sites (#1349)
- 43bba697 test(knowledge): isolate fixture database connections (#1360)
- 8c004cbb test(knowledge): control graph rate-limit assertion clock (#1358)
- 587cf57c feat(identity): add privileged approval contracts and secure OTP primitive (#1338)
- 073634e2 feat(identity): preserve signed assurance claims and add step-up guard (#1347)
- 31640a78 fix(ops): encode passwords in runtime database URLs (#1359)
- 366516ed fix(ops): verify expected deployment service health (#1327)
- 29e4884c fix(ops): require trusted restore smoke checks and valid recovery windows (#1329)
- 6a57a699 test(sow): add map-reduce golden case (#884)
- d88f022e test(identity): define disposable assurance realm fixtures (#1357)
- aa81e7d3 feat(ops): validate coherent OpenBao runtime bundles (#1345)
- cf11a386 feat(identity): persist bound approvals and provisioning operations (#1375)
- 6902c853 feat(contracts): define admin rules workspace contracts (#1350)
- c031f8ca test(identity): add SMTP contract attack regressions (#1268)
- 30003b9f feat(hosting): protect runtime secret publication (#1348)
- 49bade52 feat(identity): persist scoped approval and fenced provisioning (#1339)
- 8e05a8d4 test(identity): verify signed login assurance in disposable rehearsal (#1330)
- ab9bde40 feat(identity): reconcile operation-owned silent Keycloak provisioning (#1380)
- b8af988c feat(hosting): validate immutable boot policy (#1382)
- 5334c959 [E-SMTP] Execute accepted invitation provisioning checkpoints (#1385)
- b71a7dcd [WG-14] Host egress evidence collector (WG14-T04) (#1366)
- 3a5debea [Admin Masters] Rules lifecycle, review, settings, UI and BuLLM samples (#1351-#1355) (#1373)
- 0e19de29 [E-Identity] Establish a tenant-first invitation transaction lock order (#1395)
- 39eada09 [E13.6] Claim grader jobs atomically before processing (#1392)
- 7ddcea09 [E16.3] Coordinate a bounded boot activation transaction (#1389)
- e2d44305 [E16.3] Package OpenBao host service and fail-closed readiness (#1401)
- 97601f82 [CI] Allow the expanded required RBAC suite to finish within its job budget (#1405)
- 2079d617 [E-Identity] Gate provisioned login on durable membership activation (#1388)
- 23c30865 [E-Identity] Protect provisioning ownership attributes in the canonical Keycloak profile (#1397)
- a13b39fe [E2.5] Align real-Keycloak browser tests with the current login form (#1400)
- 460f7d5a [CI] Retire Jenkins proposal and keep GitHub Actions as the sole CI system (#1407)
- a9d38601 [Tests] Measure masters scan request latency after preparing test input (#1410)
- bf8f194c feat(hosting): verify reader container identity and cgroup limits (#1403)
- bc48bd09 feat(hosting): reconcile reader isolation and complete mount inventory (#1414)
- 23c15d8e docs(identity): define durable session persistence contract (#1417)
- 026e5e73 feat(hosting): bound owned command execution and cleanup (#1418)
- 2da11684 [E16.3] Resolve pinned Compose reader plans for activation (#1421)
- e7a81ca6 fix(deps): update DOMPurify to patched 3.5 release (#1423) (#1424)
- 2a33ef20 [DB02] Enforce tenant-consistent project membership relationships (#1422)
- 29e1887e fix(contracts): validate safe email headers and template names (#1391) (#1393)
- ef9769a3 [DF-15] Idempotent Temporal activities: ingest (#1426)
- 41e3088a fix(ingestion): never purge a document a frozen Workflow uses (#1428) (#1429)
- 0d6604eb fix(ingestion): parse every risky format in the isolated child (#1430) (#1432)
- 890c64e7 feat(contracts): SOW version verification (#1431) (#1433)
- 2db0fe74 chore(deps): upgrade filelock to 4.3.3 for its CVEs (#1446) (#1447)
- 4f3045f7 fix(identity): let an FDE in two tenants pick one at sign-in (#1448) (#1450)
- 18bfb3f8 fix(frontend): tell the user when the login username is cut at its cap (#1444) (#1445)
- 322253fe fix(ingestion): never send a hosted site's browser to a localhost upload endpoint (#1442) (#1443)
- dad8fddb [DF-30] 2/3 Record what a staged SOW generation could not check (#1434)
- d0a947a6 [DF-30] Tell the FDE when a generated SOW is only partially verified (#1435)
- 0cf0a986 fix(sandbox): write /etc/sbam-template in the template image and refresh its build hash (#1451)
- 52ab9cff feat(build): record the passing contract and schema evidence the certifier requires (#1452)
- bb587fb7 feat(llm): answer chosen aliases through a Claude Code CLI sidecar (LLM_CLI_ALIASES) (#1454)
- b678b275 fix(client): pass the MCP session headers through /api/proxy (#1453)
- 6cb236a3 feat(build): agent package mode core: template 1.1.0, package rules and a limited database role (#1456)
- 389fcb64 feat(staging): compile the Workflow UI bundle for the Staging preview in a network-less container (#1459)
- 37a2af5c feat(build): the agent stage, correction, diagnosis and review for agent package mode (#1458)
- 1e25a4ed feat(test): read the structure of a package's inputs before writing its test data (agent mode) (#1457)
- 9fa171db feat(contracts): the schema review contracts (step 1 of the schema reviewer) (#1460)
- d7fd06f3 feat(agent): Claude Code CLI sidecar and Cognee gateway for local development (ADR 0052) (#1455)
- 5b3b5b3b fix(frontend): follow the backend's work to the next step in the workbench (#1461) (#1462)
- 43913bfd fix(frontend): fit, pan and zoom the Index knowledge graph (#1463) (#1464)
- 09362299 fix(deps): clear the client audit in dev tooling (#1465) (#1466)
- 7cf745ab fix(masters): a rule needs its Rule / Type / Description (#1467) (#1468)
- 913562ad fix(masters): say how the Tool Factory count splits, and chip uncategorised tools (#1470) (#1472)
- 7f0ef079 fix(identity): the login card always asks Keycloak for the credentials (#1471) (#1473)
- b3ac7a0f fix(masters): look-alike ids are duplicates, and a duplicate says so (#1469) (#1474)
- 22a4aa1b fix(masters): the workbook README dictionary has blank rows (DIG-35) (#1476)
- 8d66b829 fix(identity): harden_realm sets the BuLLM login theme on a deployed realm (#1477) (#1478)
- 264c0859 fix(masters): an unchanged export no longer re-imports as Updated (#1479) (#1480)
- d37c5c7f Merge pull request #1488 from solutionsDigibull/db-auth/central-authority-integration
- aa9e3f63 Merge pull request #1489 from solutionsDigibull/sow-revert/contract
- 1dc88660 Merge pull request #1486 from solutionsDigibull/1484-context-readiness-rename
- e76ccd09 Merge pull request #1482 from solutionsDigibull/1481-ingestion-approve-archive
- ca00d17a Merge pull request #1485 from solutionsDigibull/1483-context-sync-approve
- 9c9fa28d Merge pull request #1491 from solutionsDigibull/dig-7-invite-diagnostics
- 76a48763 Merge pull request #1493 from solutionsDigibull/1492-engineering-hardening-checkpoint
- f75aba5a fix(tests): e13_2 fixtures satisfy the tenant/project lineage constraints (#1494) (#1498)
- 6c66348e fix(deploy): secrets readable by non-root services; Postgres TLS from a root-prepared copy (#1495) (#1496)
- 151c90f7 chore(ci): reconcile the pg connection budget checker, size the worker pool independently (#1501)
- 24c3b52d [testing] fix: integration fixtures get real tenant lineage; claim race runs as sbam_app (#1502)
- 7aaeb244 feat(sow): revert a scope change to the approved SOW (endpoint and button) (#1490)
- 85c2828b [E?] fix(db): code_attempts.manifest_id references sub_skill_manifests (#1500)
- 9dbf69d8 fix(auth): R-F1-003/004 — legacy runtime role boundary, lease routine drift, column-level INSERT gap (#1503)
- 87e61af9 chore(deps): replace vulnerable orjson 3.13.0 with the meteorjson fork (#1504)
- a7580ded fix(workers): stop blocking the event loop and swallowing cancellation (#1505)
- 050345c5 chore(workers): remove verified dead code in ingest and knowledge (#1506)
- 85dc02d1 feat(engineering-metadata): add inspect/search/update/regenerate verbs (#1507)
- 72db5de9 perf(scripts): add reusable benchmarks measuring already-shipped fixes (#1508)
- 92229c08 refactor(build): dedupe identical tar-reading logic (#1509)
- 70679845 feat(dev): add scripts/dev/map.py, a module map read from docstrings (#1510)
- 2f9288a6 feat(sandbox): shared CubeSandbox host, gateway, egress evidence, backups and reboot runbooks (server-side work) (#1512)
- 9a27f3c1 [CI] Self-hosted runners: per-job profile routing, off by default (#1440)
- 8eeab4dc refactor(workers): dedupe gone/load/transition/dispatch across the ingest stages (#1513)
- 52ad916b perf(api): cache the httpx client for the keycloak readiness check and bifrost preflight probes (#1518)
- bb90d2d1 refactor(workers): dedupe run-mirror/notify across 4 standalone workflows (#1515)
- e4ad94dc perf(workers): cache the storage backend in certify activities instead of per-call (#1516)
- cd001e96 fix(workers): isatvon macros use set_error_reason, not load-mutate-commit (#1517)
- fb04b632 feat(engineering-metadata): add first-party component metadata (mandate 4) (#1519)
- fc67a1b3 refactor(workers): dedupe the Schedule(...) builder across 6 recurring jobs (#1521)
- 8d202fdf refactor(workers): dedupe the build-stage failed() audit writer (#1522)
- 5b7eee6f refactor(api): dedupe the Attribution canonical-stringify helper (#1523)
- 72f104d6 refactor(api): dedupe the dialect-select insert factory (#1524)
- d5573c61 perf(scripts): add a benchmark measuring the storage-backend cache (#1525)
- 45963dcd fix(workers): guard build_context's zero-chunk division; remove dead sow code (#1527)
- ee097c00 refactor(workers): dedupe SowRegenerate's run-mirror-then-notify into run_status.py (#1526)
- 3b64ff9c fix(workers): remove dead reason code; fix always-false symlink check (#1528)
- 5b3616ae fix(workers): crash regenerating a Macro Skill with zero Sub-Skill rows (#1530)
- d54eb377 refactor(workers): dedupe IsatvonRegenerate's run-mirror-then-notify into run_status.py (#1529)
- b196dad0 perf(workers): stop blocking the event loop in build_bundle's CPU step (#1531)
- 0dd11c82 perf(workers): stop blocking the event loop in GenerateTests.run (#1532)
- 5fd370ec fix(api): lock the Workflow row before the change-note count check (#1533)
- c52a35bf refactor(api): dedupe LlmCallRepository's always-a-project scope predicate (#1534)
- 223ab081 refactor(api): remove workflow_commit's dead Evaluation.ui_record field (#1535)
- 8708119c fix(api): masters scan idempotency checks the newest accepted row, not the first (#1536)
- 1d130f9e [Reconciliation] Refuse a pasted secret in a connection's test URL (#1537)
- c9a2bc26 [E1.7] Pipeline start times out on the project row lock (409) and leaves the project in KNOWLEDGE_FAILED (#1547)
- 2d01cc29 [DIG-41] Admin Activity shows the server audit log instead of a browser-only log (#1543)
- 02e4707a fix(admin): Users & Roles lists invitations; Invite user creates one (#1545) (#1546)
- b79f331f [Context] Verify: LLM-written questions and answers from the knowledge graph (#1539)
- 97a7957c [DIG-8] A two-tenant FDE is never asked which organisation: the sign-in flow lacks Keycloak's Organization step (#1541)
- 1c9e6c6f fix(api): a deployed API refuses a localhost upload address (#1553)
- 61e9ab2c test(e2e): upload smoke test at the start of the acceptance run (#1554)
- f2b98dad fix(ingestion): the upload dialog has a real, labelled file input (#1555)
- a5fd21b6 fix(api): evals dashboard no longer drops a quiet Sub-Skill's newest run (#1538)
- 01ae726a test(a08c): pin the clock in the concurrent burst test (minute-boundary flake) (#1520)
- 20847389 perf(sandbox): reuse one httpx.AsyncClient for the egress collector (#1514)
- 3784e453 Reconciliation: integration/local-20261211 into dev (#1556)
- 2b7912fb fix(auth): AUTH-04/AUTH-08 double-credential-prompt stopgap (#1561)
- d982f91e perf(proxy): compress Keycloak auth-host responses (#1562)
- 90a42c3e fix(client): AUTH-02 no-tenant screen tells the user how to recover (#1563)
- 092cd4ff fix(identity): reconcile the missing email_verified Keycloak mapper (realm drift) (#1567)
- cff5b829 fix(identity): enable tenant/workspace selection by default (AUTH-01/AUTH-02/AUTH-10/HOST-01) (#1568)
- db5f355b docs(auth): note WrongPortal branch is currently unreachable (#1565) (#1569)
- 8cbaeb87 fix(identity): add email_verified mapper reconciliation to harden_realm.py (#1564) (#1577)

### 9. Evidence and remaining audit limits

- Bundle: baseline `96dd5cc5`, upstream snapshot `8cbaeb87`, reconciliation squash `3784e453`; `pub/dev` is older (`b3ac7a0f`). The release document records integration checkpoint `05197c33`; do not equate it with the squash or latest tip.
- Source anchors: `docs/adr/0052-claude-code-cli-agent.md`, `0053-unified-customer-identity-and-session-policy.md`, `0060-realm-emits-acr-from-real-factor-completion.md`; `docs/security/central-authority-storage.md`, `finance-authority-contract.md`, `integration-status.md`; `docs/RELEASE-2026-12-15.md`; migration paths above; original uploaded CHANGELOG.
- Historical threads retrieved: identity/tenancy, database review, reconciliation, hosting, CI, Claude runtime and documentation discussions. Retrieval is not a complete export of every ChatGPT thread. Git bundle lacks GitHub PR discussions, live CI conclusions, uncommitted/server-only files and remote URL metadata.
- Remaining: individual internal reconciliation patches and all changed source files require deeper comparison; final-hash regression, populated migration, runtime grants, browser flows, provider/SMTP, sandbox and restart acceptance are not established here. Do not claim exhaustive audit or production readiness.
- Maintenance: this file is a proposed consolidated changelog, not a new permanent documentation category. Retain the original fine-grained changelog until maintainers reconcile it; keep ADR rationale and release test logs in their existing authoritative files.
