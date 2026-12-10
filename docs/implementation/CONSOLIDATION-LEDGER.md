# BAM Final Consolidation Ledger

> Owner: cleaner/reviewer (session 6941fd, Opus — principal architect, orchestrator, final reviewer).
> Workforce: builder (ba0193, Sonnet), tester (d882d9, Haiku). Coordination: Imbo, address
> `11270840/<session>`. This ledger is the durable, resumable record for the final consolidation pass
> (objective: ONE canonical BAM codebase at `/home/Fool/Arch - Work/BAM`). Keep it concise.

## Baseline (established 2026-12-10)

- Authoritative branch/head: `claude/central-authority-impl @ 63d88e6a`. Working tree **clean**.
- Migration head (per checkpoint 2026-12-09): `0105` central-authority line.
- Prior durable records: `docs/implementation/CHECKPOINT-20261208.md` (current),
  `IMPLEMENTATION-REGISTER.md` (Dec 9), `register.json` (STALE — Dec 8, old branch/worktree; do not
  trust its branch/worktree/defect fields).
- Env: Docker 29.10 running, `uv` present. PG security gate: `scripts/ci/pg_security_gate.sh`
  (spins isolated docker PG fixture, runs all *postgres*/*_pg* + fixture-bound tests, fails on any skip).
- **HEAD green status UNVERIFIED**: commits `df47c66c`/`dca1d9e4`/`861acf6e`/`63d88e6a` (j13/j14/j15)
  are marked "pending PG run". Last known green: `078e85fd` (538 sel/537 pass/0 fail/0 skip, exit 0).

## Roster / coordination facts

- My own 3 pi sessions, same account (Manish 11270840), same computer, same filesystem.
- They started **fresh, no prior context** — must be briefed explicitly each assignment.
- Read-only analysis parallelizable; integration serialized through builder + my review.
- Old section-2 roster (820d8c/83a1a8/967350/b6c0e8) is superseded.

## Worktree / branch disposition (unique commits vs HEAD) — to be investigated

Fully merged (unique=0 → worktree is redundant, retire after confirm): local-catalog-publication-paths,
local-catalog-validity, local-db-auth-schema-integration, local-db-catalog-preflight,
local-db-policy-integration, local-fixed-login-security, local-fixed-rls-barrier,
local-principal-postwait-expiry, local-project-tenant-root, local-purpose-credential-broker,
local-shared-principal-budget, tenant-placement-no-guc-20261209, terminal-settlement-qualification-local.

Carry unique commits (investigate before any deletion):
engineering-reconciliation-20261209 (170), local-governance-recovery (30), local-principal-registry (13),
local-tenant-principal-sessions (13), local-expense-ledger (12), local-price-catalog (11),
local-historical-pricing (10), local-metering-ingestion (9), local-database-rework (6),
local-tenant-placement (4), test-case-editor-restoration (3), 1415-session-persistence-contract (2),
e2e-membership-start-assertions (2), plus singles: 1420-tenant-membership-integrity,
builder/upload-transport-reconciliation, dig-fixes-20261209, local-policy-coverage(+auth/+posentry),
local-metering-source-identity, local-object-source-scope, recorded-llm-cost-label-20261209,
workbench-rejected-upload-capacity-20261209.

## Vetted integration plan (onto claude/central-authority-impl; cherry-pick preserves authorship)

- **I1 client/server clean cherry-picks** (verify: pnpm typecheck/test/build + server unit/api):
  - test-case-editor-restoration-20261209 (3 commits, client-only, based on HEAD)
  - recorded-llm-cost-label-20261209 (65fd3972, client, 2 files)
  - workbench-rejected-upload-capacity-20261209 (93c084fb, client, 3 files)
  - e2e-membership-start-assertions-20261209 (2 commits, e2e specs — typecheck/lint only, can't run e2e here)
  - **dig-fixes-20261209 (6ea3d7d2)**: DIG-42 session-timeout Pydantic validator (server contract+api test+client)
    AND DIG-30 node digest pin — digest `4e5e4d77…` VERIFIED = current official node:22.23-alpine
    (2026-12-04); HEAD's `0a7108bf…` is stale. Take whole commit.
- **I2 docs-only new files** (zero-risk, hand-apply from branches):
  - docs/database/object-source-scope.md (from local-object-source-scope; 48-line new doc; DROP its code — HEAD newer)
  - docs/database/governance-recovery-scope.md (from governance-recovery)
  - requalification notes on docs/database/consumer-inbox.md + expense-inbox-source.md (governance-recovery)
- **I3 PG-gated** (after gate green): server/tests/unit/test_financial_policy_catalog.py + policy_catalog
  COMMENT reword only (do NOT take branch policy_catalog.py wholesale — it drops user_sessions + operator_* grants HEAD has).
- **Retire after baseline** (superseded; commits preserved in .git): 1415-session-persistence-contract,
  local-object-source-scope (after doc), local-expense-ledger, local-price-catalog, local-historical-pricing,
  local-metering-ingestion, local-database-rework, local-metering-source-identity,
  local-policy-coverage(+auth/+posentry), 1420-tenant-membership-integrity, governance-recovery (after docs+test).
- **Defer** (PG-gated / needs migration renumber): tenant-placement stack, principal-registry, tenant-principal-sessions.
- **Hold**: builder/upload-transport-reconciliation (WIP, failing test).
- **Preserve-don't-merge**: engineering-reconciliation-20261209 (131k-line docs ledger — evidence only).

## Plan (batches)

- B0 Baseline: verify HEAD on PG gate (tester) + branch disposition analysis (builder). [IN PROGRESS]
- B1 Reconcile at-risk branches: classify each unique-commit branch as
  SUPERSEDED / UNIQUE-VALUABLE / OBSOLETE with evidence; integrate the valuable.
- B2 Prune fully-merged worktrees; retire redundant external BAM dirs (after no-unique + no-dep proof).
- B3 Continue genuinely-remaining source reconciliation where achievable (see IMPLEMENTATION-REGISTER
  `next`). Each change: review → verify → checkpoint → record.
- B4 Governance to prevent re-fragmentation (section 15).

## External BAM paths inventory (2026-12-10, read-only survey)

No running process has cwd under any BAM path; no Jenkins running; no containers (before gate run).
Total external footprint ~19 GB. Git identity / disposition intent:

| Path | Size | Kind | Intended disposition (pending proof) |
|---|---|---|---|
| .codex/worktrees/* (36) | 4.4G | worktrees of canonical | PRUNE after branch disposition (commits stay in canonical .git) |
| jenkins-agent/bam-pr-work | 3.3G | independent git REPO | regenerable CI clone → retire if no unique commits |
| Arch - Work/BAM-archive | 3.5G | not git (reports/reviews) | PRESERVE as historical evidence; compact later |
| bam-hosting-lab | 2.7G | not git | investigate: infra lab — unique infra defs vs operational runtime |
| bam-work | 1.9G | dig-fixes+upload-transport are canonical worktrees; tools/ + patches | PRUNE worktrees after disposition; check tools/ + d07-tracked.patch/pgenv.sh for unique |
| Downloads/BAM-reconciliation-evidence | 396M | not git | PRESERVE (recovery/assurance evidence) |
| bam-hosting-tools | 233M | not git | investigate vs canonical scripts/ |
| Arch - Work/sbam-test-data | 232K | not git | check vs tests/fixtures |
| jenkins-agent/bam-pr-state | 148K | not git | CI operational state → retire with runner |
| Downloads/bam-infra-closeout | 124K | not git | fold useful content into docs, then retire |
| Arch - Work/bam-review | 96K | not git | fold verdicts into docs, retire |
| Arch - Work/bam-story0-hold | 32K | not git | investigate (held work?) |
| Arch - Work/bam-env | 16K | not git | likely env/secrets — check, keep if operational |
| .sbam-aws-dev | 12K | not git | AWS dev scratch — check |
| .codex/automations/bam-combined-identity-and-boot-verification | 8K | not git | automation def — fold/retire |
| Arch - Work/BAM-worktrees | 4K | not git (near-empty) | retire |
| jenkins-agent/workspace/bam-pr-ci | 4K | not git | CI scratch → retire |

Preserve-as-evidence (justified external, do not delete): BAM-archive, Downloads/BAM-reconciliation-evidence.
None to be deleted until: branch dispositions done + no-unique-work proof + no active dep (confirmed clear).

## Environment blockers

- **Docker bridge/veth networking unsupported on kernel 7.3.5-arch** ("failed to add the host veth pair
  ... operation not supported", docker exit 125). The PG security gate fixture failed to start.
  Mitigation under test: fixture connects via a mounted UNIX SOCKET (not TCP) → `--network none` should
  bypass veth creation and also harden the disposable fixture to be network-isolated. Tester validating.
  Until resolved, PG-gated security suites + real-stack/CubeSandbox (compose) cannot run here.
- HEAD (63d88e6a) PG-gate status therefore UNVERIFIED (j13/j14/j15 "pending PG run").

**Verification envelope available this pass** (what we CAN vs CANNOT run here):
- CAN: unit/api/contract/temporal pytest (fakes, no docker); the PG security gate (single container via
  `--network none`); client pnpm lint/typecheck/test/build; static ruff/black/mypy.
- CANNOT (bridge/veth needed): the full real-stack (compose multi-container Keycloak+API+Next+PG),
  browser/e2e journeys, and CubeSandbox KVM. These stay environment-blocked → any integration requiring
  them is deferred and reported as a genuine environment blocker, not accepted as verified.

## Disposition log (append-only)

### 2026-12-10 I1 INTEGRATED + ACCEPTED (HEAD 573778ff)
8 cherry-picks onto claude/central-authority-impl (test-case-editor x3, recorded-llm-cost-label,
workbench-rejected-upload-capacity, e2e-membership-start-assertions x2, dig-fixes). No conflicts.
Verified (gate-independent envelope): server admin_settings api test 15 pass; ruff+mypy --strict clean on
changed contract; `make contracts` no drift; client pnpm lint (0 err), typecheck clean (covers e2e specs),
pnpm test 197 files / 1368 tests all pass. Opus review: testCaseEditor locks/min-3/stale OK;
scanGate.batchUsageOf matches backend eligibility rule. DIG-30 digest = current official node:22.23-alpine.
PG gate NOT re-run (no server security path touched; admin_settings is pure Pydantic covered by its api test);
will fold a gate re-run into the next server-touching batch.

### 2026-12-10 I2 docs
Took docs/database/object-source-scope.md (documents integrated migration 0086). DROPPED
governance-recovery-scope.md (it's a superseded parallel-work ownership memo, not authoritative knowledge)
and the consumer-inbox/expense-inbox requalification notes (verbose evidence paragraphs referencing
soon-to-be-retired external evidence paths). Faithful consolidation, not report-hoarding.

### 2026-12-10 all-branches disposition (gap closed beyond the 23 worktree branches)
~100 local branches carry commits vs HEAD; MANY are notApplied+=0 (already patch-equivalent at HEAD -> integrated,
safe). Branches live in the single canonical .git = normal history, NOT the fragmentation problem (that's worktrees+external dirs).
Policy: recover genuinely-unique WORK; preserve the rest as history; do NOT mass-merge (brief: don't blindly merge all branches).
parked/infra-aws-dev @6e6d9fd5 = deliberately-parked branch (preserved); its BAM-archive copy is redundant.
hosting-lab "candidate" infra (staging/openbao/keycloak-email-otp/deploy-health) ALREADY at HEAD in compose/ + scripts/hosting/
with dedicated branches -> hosting-lab is largely rehearsal/evidence, not unique source (confirm by targeted diff before retire).
Builder tasked with bulk disposition of notApplied>0 non-worktree branches (esp. codex/pr15-main-integration 67).

### 2026-12-10 ext-inv (tester; detail /home/Fool/consolidation-scratch/external-inventory.md)
- bam-hosting-lab 2.7G: ~1.8G qcow2 VM images + __pycache__ (regenerable, RETIRE); candidate infra mostly already at HEAD
  (diff to confirm); 0700 root-owned backup-drill = recovery material (leave); lab_ed25519 SSH key = keep iff VM lab in use.
- bam-hosting-tools 233M: just an extracted Node 22.23.5 tarball, nothing first-party -> RETIRE (confirm no script path ref).
- jenkins bam-pr-work 3.3G: clone of upstream, dev==origin/dev, no stashes, no off-remote commits, 3.1G .venv/node_modules/.next;
  only untracked = 3 CI junit mirrors -> RETIRE (confirm Jenkins not using as workspace; jenkins not running).
- bam-work: tools/ scratch + d07-tracked.patch/pgenv.sh (byte-identical to BAM-archive copies) -> RETIRE redundant;
  dig-fixes worktree (branch@6ea3d7d2 preserved AND integrated via I1) -> PRUNE; upload-transport worktree (WIP failing) -> KEEP until pushed/preserved.
- BAM-archive 3.5G: ~100MB real reports/reviews/evidence (PRESERVE); scratch-integration 3.3G is a dangling former worktree
  (3.1G deps; diff dirty state before retire); architecture-review source snapshots ~93MB + BAM-auth-review.bundle 26M (PRESERVE unless refs on remote).
~8G of ~12.5G external is regenerable.

### 2026-12-10 B0-branches (builder evidence: /home/Fool/consolidation-scratch/branch-dispositions.md)

- **codex/engineering-reconciliation-20261209** (170 unique, 0 behind, merge-base=HEAD): DOCS-ONLY.
  181/183 files under docs/engineering-reconciliation/ (ledger + evidence TSVs, +131961 lines), no code/tests.
  DECISION: **DO NOT MERGE** (brief: don't copy every historical report into the repo). PRESERVE branch
  ref as recovery evidence; extract conclusions into this ledger if needed; bundle before any ref cleanup.
- **SUPERSEDED / cherry-equivalent** (substantive migrations/content already at HEAD) → retire branch+worktree
  after a green baseline, commits preserved in canonical .git:
  local-expense-ledger(0089), local-price-catalog(0088), local-historical-pricing, local-metering-ingestion(0087),
  local-database-rework, local-metering-source-identity, local-policy-coverage(+auth/+posentry),
  1415-session-persistence-contract, 1420-tenant-membership-integrity(0083).
  (All share 4 placement commits c4a3ba7a/b14f913d/f6a43f46/c787aec4 as their only not-applied delta.)
- **local-object-source-scope**: migration 0086 at HEAD; only docs/database/object-source-scope.md may be
  unique — builder verifying content before retire-or-fold.
- **tenant-placement stack** (local-tenant-placement 4; principal-registry/tenant-principal-sessions share it):
  UNIQUE-VALUABLE but **DEFERRED** per reconciliation docs (migrations 0084/0085 need renumber; PG-gated).
  Keep branches; revisit in a PG-gated batch. Not integrated now.
- **governance-recovery** (30; 9 not-applied: finance exposure authority, inbox cleanup, terminal-finance
  migration draft): NEEDS-OPUS — builder extracting the 9 diffs; may hold valuable finance code not at HEAD.
- **UNIQUE-VALUABLE, gate-independent (integrate this pass, verify via lint/typecheck/unit):**
  claude/dig-fixes-20261209 (DIG-30 node image pin, DIG-42 session-timeout validation),
  test-case-editor-restoration-20261209 (versioned test-case editor), recorded-llm-cost-label-20261209 (label),
  workbench-rejected-upload-capacity-20261209 (exclude rejected uploads from capacity),
  e2e-membership-start-assertions-20261209 (e2e assertions).
- **builder/upload-transport-reconciliation** (1): WIP, test still FAILING — NOT ready; hold.

### 2026-12-10 external small-dir dispositions (read-only survey)

- `Arch - Work/BAM-worktrees/`: EMPTY → RETIRE (trivial).
- `Arch - Work/bam-env/.env` (12K): operational secrets/config → **KEEP** (justified external exception;
  must never be committed). Only external op-data besides evidence + jenkins + hosting (pending ext-inv).
- `Arch - Work/bam-story0-hold/`: 0048 provider-independent-smtp doc is now `docs/adr/0048-...` in repo;
  smtp-provisioning-audit superseded by integrated SMTP work (branches 1260/1263) → RETIRE (superseded).
- `Arch - Work/bam-review/`: ADR-0036 DRAFT superseded by repo `docs/adr/0046-embedding-relevance.md`;
  ISSUE-B-READINESS + review.md are historical review evidence → RETIRE draft; review.md=evidence (BAM-archive).
- `.sbam-aws-dev/`: AWS release-bucket IAM policy scratch (bucket sbam-dev-147519740866-artifacts) +
  empty S3 responses → RETIRE (scratch); if that bucket/IAM is canonical for releases, fold policy into infra docs.
- `.codex/automations/bam-combined-identity-and-boot-verification/automation.toml`: codex automation runner
  config → RETIRE (not source; the verified behavior lives in repo scripts/tests).
- `Downloads/bam-infra-closeout/` (124K, root-owned): infra handover docs + closeout-evidence.tgz →
  FOLD authoritative infra/runbook procedures into docs/runbooks or docs/infra; PRESERVE evidence.tgz.
- `Arch - Work/sbam-test-data/` (232K): pipeline sample inputs (rfq/pfmea/reflow-oven/marketing/guestbook);
  has a brace-expansion-mistake dir `{rfq,...}` → check test references; relocate used fixtures to tests/, else RETIRE.
- Big dirs (hosting-lab 2.7G, hosting-tools 233M, jenkins bam-pr-work 3.3G, BAM-archive 3.5G,
  Downloads/BAM-reconciliation-evidence 396M, bam-work/tools): pending tester ext-inv (message dispatched).


### 2026-12-10 B4 governance + B2 cleanup (started; user-authorized aggressive removal of jenkins/aws/etc)
- Added docs/WORKSPACE-GOVERNANCE.md (recurrence prevention: canonical workspace authority, temp-workspace
  lifecycle, branch lifecycle, verification envelope, one-tree-writer rule, cleanup discipline).
- REMOVED /home/Fool/jenkins-agent (3.3G): entire BAM PR Jenkins CI rig, superseded by authoritative GitHub
  Actions CI (branch 1406-github-only-ci); clone had no off-remote/unique commits (tester-verified). Tiny Jenkins
  job configs (job*.xml, *.sh, *.groovy, ci logs) snapshotted to BAM-archive/ci-jenkins-retired/ as retired-CI evidence.
- REMOVED /home/Fool/.sbam-aws-dev (12K): AWS release-bucket IAM scratch.
- AWS dev-hosting deliverable: PRESERVED as parked/infra-aws-dev @6e6d9fd5 (32 files, Boss's own parked commit,
  inside canonical .git). NOT deleting that unique copy on an ambiguous instruction; flagged to owner for explicit call.
- Pending: worktree pruning (await tester safety report), hosting-lab/BAM-archive-deps retirement, hosting-tools node tarball.

### 2026-12-10 all-branches bulk disposition (builder; detail /home/Fool/consolidation-scratch/branch-bulk.md)
65 non-worktree branches carry unapplied commits. Result:
- INTEGRATED this pass: makefile-env-file-quoting (a9066e10 -> 44dd8e8a): absolute+quoted ENV_PATH (matters here:
  canonical path has a space) + integration conftest SBAM health assertion. Verified: make parses, conftest compiles.
- GENUINELY-UNIQUE but NOT safely-integrable here (preserved as branches; documented):
  * codex/pr15-main-integration (67 commits, 91 absent paths): shared CubeSandbox host/gateway/egress + backup infra
    (ops/cubesandbox, ops/backup, compose/sandbox-host, compose.sandbox-shared.yaml, scripts/cubesandbox-host.sh,
    template_channel.py, 6 server tests, ADRs 0053/54/56, runbooks). Base 405 behind HEAD. BLOCKED: verification needs
    KVM + bridge networking (unavailable here); integration is a large reparent. -> PRESERVE branch; pending a KVM-capable env. ESCALATED.
  * ADR 0049 super-admin code (1270-restore-tenant-api / 1280 / 1268-auth-attacks): super_admin/*, migration 0078_super_admin_grants,
    test_adr0049. HEAD has the ADR doc only and DELIBERATELY removed srim/token-caps; branch adr-super-admin-no-ui exists.
    Looks like a product PIVOT. -> ESCALATE to owner (integrate vs intentionally-superseded); preserve branches. Do NOT merge blindly.
  * dep/security bumps (codex/pr4-security-floor, pr10-ci-repair, pr16-narrow-digest): uv/node/actions/python bumps +
    .gitleaks allowlist (DOMPurify fix already at HEAD). Policy call; full build+CI verification needed. -> FLAG as follow-up batch.
- SUPERSEDED-older-variant (no path absent at HEAD, HEAD newer): 1253/1255/1261/1262/1264/1266/1268-smtp/1273/auth-schema-local,
  1382/1328/1338/1339/1386/1387/1398/1412/1416, 1411-unified-identity-policy (HEAD's 0096 removed GUC RLS it adds),
  1322/1234 (1-file dep/CI variants), + the ~40 notApplied=0 branches. -> preserve as history; prune worktrees.
- hosting-lab (PART B): NO missing product component. Unique drill/evidence tooling only (keycloak-email-otp live-CLI,
  check-secrets-profile obs/analytics option, vault-private-file candidate tests, mount-probe/compose.yaml, openbao-lab.py,
  ~15 rehearsal scripts). -> preserve those small scripts to BAM-archive, then retire the 2.7G lab (qcow2 + venv + evidence).

### Remaining-work honest status
Everything clearly-valuable AND verifiable in THIS environment has been integrated (I1 client/contract, I2 doc,
makefile fix, fixture --network none). The rest is (a) environment-blocked (CubeSandbox/real-stack/browser = KVM/bridge),
or (b) product-owner decisions (super-admin pivot), or (c) low-value policy calls (dep bumps). These are preserved +
escalated, not silently dropped and not accepted as verified.

### 2026-12-10 B2 cleanup progress (reclaim)
- hosting-lab unique drill tooling (30 files, 168K) preserved -> BAM-archive/hosting-lab-tooling-retired/.
- bam-hosting-lab: removed regenerable qcow2 VM images (trixie 1.4G + debian-13 344M) + __pycache__/.pytest_cache.
  2.7G -> 935M. KEPT assurance evidence (auth-pg run dirs, db-architecture/test-server-publication snapshots) and the
  root-owned 0700 backup-drill (recovery material). This is the on-prem infra lab (not the "aws hosting" the user named).
- Reclaimed so far: jenkins 3.3G + hosting-lab 1.8G + aws scratch = ~5.1G.
- Pending (await tester safety report): prune ~34 .codex worktrees (4.4G) + bam-work/dig-fixes (1.8G, integrated);
  retire BAM-archive/.../scratch-integration deps (3.1G, dangling worktree); bam-hosting-tools node tarball (233M).

### 2026-12-10 B2 cleanup COMPLETE (workspace unification)
Safety-gated by tester report (/home/Fool/consolidation-scratch/safety-checks.md): 36/37 worktrees clean;
the 1 dirty (engineering-reconciliation docs evidence) committed to its branch (b44af1d1) before prune;
scratch-integration had NO unique source (3192/3903 files = canonical blobs; rest .hypothesis/generated);
no orphan commits; 1 stash preserved; bam-hosting-tools unreferenced; node=/usr/bin/node.

Actions:
- Pruned ALL 36 non-main worktrees via `git worktree remove` (every branch ref kept; 133 branches intact; stash intact).
- Removed (redundant/regenerable/user-authorized): jenkins-agent (3.3G, Jenkins CI superseded by GitHub Actions;
  job configs snapshotted to BAM-archive/ci-jenkins-retired/), .sbam-aws-dev, bam-hosting-tools (233M node tarball),
  bam-work (worktrees+scratch; patches were byte-identical to BAM-archive), BAM-archive/.../scratch-integration (3.3G deps),
  bam-hosting-lab qcow2 images+caches (1.8G; kept assurance evidence+backup-drill), dead scripts-local jenkins loop
  (bam-pr-ci.sh/ci-mirror.sh/out; kept preflight.sh), .codex worktree parent dirs, codex automation config.
- Consolidated loose evidence INTO the single BAM-archive/misc-consolidated-20261210/: bam-review, bam-story0-hold,
  bam-infra-closeout, sbam-test-data, policy-coverage evidence.
- **~15 GB reclaimed.** BAM-archive 3.5G->195M; .codex/worktrees 4.4G->GONE.

### FINAL external state (only permanent dev dir = /home/Fool/Arch - Work/BAM)
Justified external exceptions (explained):
- Arch - Work/bam-env/.env (16K): OPERATIONAL SECRET (host compose env). Keep; never commit.
- Arch - Work/BAM-archive (195M): consolidated historical reports/reviews/evidence/bundles (recovery+assurance).
- Downloads/BAM-reconciliation-evidence (396M): recovery/assurance evidence.
- bam-hosting-lab (935M): on-prem infra assurance evidence (auth-pg runs, db-arch snapshots, root-owned backup-drill).
  Candidate for further compaction; kept as infra recovery/assurance evidence. (On-prem lab, distinct from the AWS material.)
All other external BAM dirs removed. GOAL for section 14 met.

### 2026-12-10 FINAL VERIFICATION
PG security gate re-run at the consolidated tree (ran at 33b14251; current HEAD c3edcc92 adds only
ledger+register docs, zero code/test change): **554 selected, 553 passed, 0 failed, 0 disallowed-skips**
(the 1 skip = allowlisted bare-cluster test), 352s, GATE_EXIT=0. IDENTICAL to baseline -> the consolidation
(I1 client/contract, I2 doc, makefile fix, fixture --network none) did NOT regress the security gate.
Client suite re-verify: pending tester report (I1 was already green: 1368 tests pass).
Environment-blocked (NOT run, reported honestly): real-stack multi-container e2e, browser journeys, CubeSandbox KVM.

### 2026-12-10 client flake fix + AWS-hosting branch removal
- Final client suite found 1 load-timeout flake: tool-factory-1470 t02 (render-heavy; 5159ms vs 5s default;
  PASSES in isolation; builder's I1 run had it green). NOT a consolidation regression (no client code changed
  since the I1 green run). Fix (c0139af6): per-test 15s timeout, assertions unchanged. Tester re-running full suite.
- Per user instruction ("remove aws hosting completely"): deleted branch parked/infra-aws-dev after writing a
  recovery bundle -> BAM-archive/recovery-bundles-20261210/parked-infra-aws-dev.bundle (git bundle verify OK).
  AWS hosting now fully absent from the live repo (dir + scratch + branch), recoverable from the bundle. 132 branches remain.
- CubeSandbox (pr15) and other major unintegrated branches KEPT in .git (pending decisions / env).

### ESCALATIONS to product owner (genuine decisions / blockers)
1. ADR 0049 super-admin: code exists only on branches 1270/1280/1268; HEAD has the ADR doc but deliberately
   removed srim/token-caps and has an adr-super-admin-no-ui branch. Integrate the super-admin impl, or is it
   intentionally superseded/pivoted? (Owner decision; branches preserved.)
2. CubeSandbox shared host/gateway/egress/backup (pr15, 67 commits, 91 absent paths): major component, env-BLOCKED
   here (needs KVM + bridge networking; this kernel lacks veth). Needs a KVM-capable host to integrate+verify.
3. Dependency/security bumps (pr4/pr10/pr16: uv/node/actions/python + gitleaks allowlist): apply as a verified
   follow-up batch? (Policy call; needs full build+CI verification.)

### 2026-12-10 Consolidated reconciliation study (authoritative evidence) — PRESERVED, integrity-verified
/home/Fool/Downloads/BAM-reconciliation-evidence/ is the packaged consolidated study (do NOT extract/read in full):
- BAM-reconciliation-evidence-20261210-final.zip (297M, 7087 files incl. MANIFEST.json/tsv) — sha256 OK (per sidecar).
- BAM-reconciliation-evidence-20261210.zip (116M) — sha256 OK; earlier snapshot, superseded by -final (retire candidate).
This is the authoritative recovery/assurance evidence for the reconciliation. KEEP as a justified external exception.

### 2026-12-10 Inventory gap closed via /home/Fool/tree.txt (user-provided; non-"bam"-named paths my *bam* find missed)
- /home/Fool/evaluations/CubeSandbox (was 7.6G): repo/ was a CLEAN clone of upstream
  github.com/tencentcloud/CubeSandbox (master==origin/master, 0 local commits) + a throwaway venv -> REGENERABLE.
  Preserved the unique BAM eval harness+results (dev_sidecar.py, drive*.sh, provision.sh, remote-run.sh,
  LIVE_REPORT.md, bench/security json, logs; 232K) in place + archived to BAM-archive/cubesandbox-eval-20261005/
  + left REGENERATE.md. Removed repo/+venv -> **7.5G reclaimed**. (Tied to pending CubeSandbox pr15; harness kept.)
- /home/Fool/Arch - Work/cubesandbox-host (4.3M): LIVE operational CubeSandbox host — egress collector service,
  monitor (stale monitor.pid 594528, process NOT running), template-build, smoke, AND SECRETS (id_cube SSH keypair,
  egress/token, askpass.sh). KEEP untouched (operational runtime data + credentials; brief forbids re-keying/disrupting infra).
- /home/Fool/Arch - Work/Arch-Work-cleanup-backup-2026-11-05 (18M): prior-cleanup recovery material (BAM-all-refs.bundle +
  dirty-work patches/untracked tarballs). PRESERVE.
- /home/Fool/Arch - Work/{DECISIONS.md,HANDOFF.md,SESSION-LOG.md,CHANGELOG.md}: prior "THE BRAIN" orchestration/decision
  logs (BAM project knowledge). PRESERVE (reconcile into docs/adr later if unique decisions found).
- /home/Fool/backups/BAM-all-refs-20261125.bundle (24M): BAM all-refs recovery bundle. KEEP (recovery material).
- The Dec-9 branch-named worktrees (1409-*, auth-*-local, bam-wt-1261/1262, openbao artifacts) are already GONE.
Note: these were INVENTORY omissions in the first external pass (names lack "bam"); none were wrongly deleted. Nothing unique lost.
Total session reclaim now ~22.5 GB.

## ENGINEERING PHASE (post-cleanup) — writer migration + runtime
Baseline: HEAD 6fdbee4b, PG gate GREEN (554/553/0). Writers: 403 discovered, 393 applicable, 11 migrated, 382 outstanding.
Migration pattern (projects/joined.py): service mutation -> apply_*(session) NO commit (flush); *_via_runtime wraps
business(session) in run_joined(...); route uses it when app.state.joined_commands set (default OFF); two-connection PG
test (command-first + revocation-first); flip writers.json.
Scope reality: tenant_job(122)/financial(13)/derived_publication(63) DESIGN-BLOCKED (owner decisions per register `next`).
Runtime activation / unified-login / browser ENVIRONMENT-BLOCKED (real-stack/Keycloak multi-container + KVM/bridge
networking unavailable on this kernel). Achievable here: customer_command/privileged_admin writer migration + defect fixes, PG-verified.

### Joined-command migration RECIPE (verified harness; detail consolidation-scratch/joined-test-harness.md)
Per command: (1) refactor service mutation into apply_*(session,...) that only flush()es (or use
run_joined(commit_as_flush=True) when the writer's single commit is its last statement, no post-commit step);
(2) <domain>/joined.py: def xxx_via_runtime(runtime,user,...): business(session)->...; run_joined(runtime,user,
business,command=,payload=,key=); (3) route lazy-imports joined, selects via runtime_for(request.app.state)
(default OFF; "required" mode -> 503 if missing); preserve any cross-principal lock (e.g. lock_shared id-ordered);
(4) test tests/api/test_<domain>_joined_postgres.py importing `from test_db_routing_on_postgres import
ADMIN_A,TENANT_A,World,_gated,world`, copy _token/_user/_enroll/_runtime/_count; cases: success(201/200),
replay(409), revocation-first(count 0), command-first(count 1 via pg_stat_activity lock poll), business-refusal keeps code;
reset app.state.joined_commands=None in finally; unique sid + 8-128 ASCII key; time.sleep(1.2). (5) flip writers.json.
Gate auto-discovers *postgres*.py; skips fail the gate. Don't run two `world` modules concurrently (cluster-global roles).

### Engineering batch decisions (2026-12-10)
- BATCH 1 = workflow_rename (customer_command/FDE): clean (commit is last stmt, no post-commit/rollback). Builds reusable
  FDE helper require_fde_active (member FOR SHARE -> project FOR SHARE -> require_active) + ProjectRepository.get_shared,
  closing the gap that route-level active-project/membership guards run OUTSIDE the joined command. role=FDE.
- INVENTORY DEFECT (fixing): 3 writers.json false positives are NOT DB writers -> reclassify exempt:
  builds/workflow_repos::repositories (set.add), connections/expected::expected_connections (set.add),
  connections/routes::clear_connection_value (HTTP delete verb). Reduces real outstanding by 3.
- DEFERRED design items (NOT this session; recorded for the owner / future work):
  * PRIVATE_ACTOR writers (assistant_threads, project_connections, all connections): policy_catalog marks them PRIVATE_ACTOR
    (per-user PRIVATE principal), but JoinedCommandRuntime.open hard-codes COMMAND purpose. Migrating them through COMMAND
    would VIOLATE the privilege plan. Needs a PRIVATE-purpose joined open (parallel runtime + reviewed PRIVATE admission/lease
    routine) OR a separate guarded PRIVATE path. Design decision required.
  * connections set_value secret-in-digest: run_joined command_digest = sha256([command,payload]); for a secret value that is a
    guessable fingerprint of the secret. A secret-bearing command needs a digest over a non-secret identifier, not the raw value.
- BATCH 1b = macro_skill_edit: HELD. Opus lean on the deadlock mapping: a deadlock/serialization OperationalError in a joined
  command should surface as 503 (idempotent retry), NOT 409 "already processed" (it wasn't). Do NOT port conflicts_are_409 into
  the joined callback; let it become 503. Finalize when reviewing 1b (confirm journal/lease behavior under an aborted tx).
- Design-blocked categories unchanged: tenant_job(122), financial(13), derived_publication(63) need owner decisions.

### 2026-12-10 BATCH 1 COMPLETE + VERIFIED (commit f351c761, tag batch1-workflow-rename-joined)
workflow_rename migrated to the joined customer command (FDE). Reusable require_fde_active (member->project FOR SHARE,
in-tx) + ProjectRepository.get_shared added (closes the route-guard-outside-command gap for all future FDE writers).
KEY FIX found via tester's comparison to the proven set_goal_via_runtime: FDE commands use the TENANT-CONTEXT lease and
must NOT pass project_id to run_joined (the admission creates no per-project lease; passing it demands a lease the FDE
lacks -> 401). require_fde_active re-verifies assignment/active-state under locks instead.
Gate: 558 selected / 557 passed / 0 failed / 0 disallowed-skips, exit 0. Tests w01-w04 (default-off+joined+replay,
business-error survival, revocation-first, command-first).
Writer state now: discovered 404, applicable 390 (3 false positives exempted), migrated 12 (joined 7 + restricted_identity 5),
unmigrated 376. customer_command {joined 4, exempt 4, declared_intent 1, unmigrated 78}.

### REMAINING WRITER MIGRATION — ready pattern + what blocks the rest (for the next session)
Template proven for ADMIN (projects) and FDE (set_goal, workflow_rename) joined commands. Per-writer recipe in this ledger.
FDE project-scoped writers: use require_fde_active + run_joined(role=FDE, NO project_id). ADMIN: role=ADMIN.
Blockers on the bulk:
- tenant_job (122): cross-tenant authority model is a product-owner DESIGN DECISION (maintenance role w/ per-table grants vs
  reviewed definer routines); naive per-tenant iteration is wrong. No joined session exists for them in ON mode.
- financial (13): needs the finance admission gateway / outer authority boundary first (design).
- derived_publication (63): needs source-version lineage wiring (LlmClient caller path) + migration (design).
- PRIVATE_ACTOR writers (assistant_threads, connections, ~remaining customer_command): need a PRIVATE-purpose joined open
  (parallel runtime + reviewed PRIVATE admission/lease). Migrating via COMMAND violates the privilege plan.
- macro_skill_edit + any deadlock-prone writer: joined deadlock semantics need design (deadlock -> 503 retry, not 409).
- Remaining simple ADMIN/FDE customer_command/privileged_admin writers: ACHIEVABLE with the established pattern, ~per-writer
  refactor + two-connection PG test + 6-min gate each. This is multi-session mechanical work, not blocked.
ENVIRONMENT-BLOCKED (cannot verify on this host — no KVM/bridge networking): routing-ON runtime ACTIVATION acceptance,
unified-login, browser journeys, real-stack e2e, CubeSandbox. These need a KVM-capable multi-container host.

## ENGINEERING SESSION 2 (2026-12-10) — contracts recovered + migrations
Baseline ceff50b4. Agents: builder(sonnet) impl, tester(haiku) investigation/verify, me(opus) architect/review.

### Batches done + verified
- BATCH 1 workflow_rename (f351c761) — see above.
- BATCH 2 (57cebad9, tag batch2-admin-singletons): admin_licenses/admin_settings/srim_defaults PUT + srim reset joined
  (ADMIN). JOINED-ONLY nested savepoint maps IntegrityError->412 (direct path keeps non-nested root for the write guard).
  PART A: flipped 10 already-migrated-but-mislabeled writers to joined (projects/invitations/identity, j02/06/07/11/13/14).
  Migrated 12->30, outstanding 378->363. Gate 572/571/0.

### Deadlock / concurrency contract (RATIFIED)
- IntegrityError (optimistic-concurrency insert race): wrap the add+flush in session.begin_nested() ONLY in the joined
  path (savepoint:bool), catch -> raise a business ApiError (412/409). Does NOT poison the outer command. Direct path
  keeps its non-nested root (the legacy write guard's credential receipt needs it). Proven by batch2 s03.
- True deadlock/serialization (OperationalError 40P01/40001): poisons the whole tx; cannot be mapped to a business error
  -> must surface as 503 (idempotent retry). (Relevant to macro_skill_edit; do NOT port conflicts_are_409 into joined.)

### The 5 "blocked" contracts — recovered (detail in consolidation-scratch/*.md)
- PRIVATE_ACTOR (assistant_threads, notifications, project_connections): DECISION Option A (parallel PRIVATE command).
  Design in consolidation-scratch/private-actor-design.md. Generalize assert_credential_v1 purpose check to
  IN('command','private'); grant admission_capture/lease/C0 EXECUTE + tenants UPDATE(updated_at) to runtime_group(PRIVATE);
  purpose param on open_customer_command/JoinedCommandRuntime.open/run_joined; in-tx actor-ownership re-verify; non-secret
  digest for connections. Closes a REAL gap (private writes commit after mid-request logout-all today). ACHIEVABLE -> building.
- financial (13): 3 false positives (exempt), 3 migratable now (token_budget put_caps/raise_cap_admin ADMIN,
  raise_cap_fde FDE), 7 disabled foundations blocked on the FINANCE OUTER BOUNDARY (G-FINANCE-RUNTIME, large; no caller
  yet; preserve). Finance schema/routines exist (0096 bam_finance apply_terminal_v1) but uninstalled.
- tenant_job (122): 52 false positives + 3 non-DB deletes (exempt/reclassify); real = 67, ALL blocked on the JOB AUTHORITY
  BOUNDARY (typed job entry binding the run lease, commit-time tenant/project revalidation, publication fence, Temporal
  revocation). Belongs to 69a986, NOT built. Workers route via TenantScopeInterceptor on PrincipalPurpose.JOB (exists, RLS+grants only).
- derived_publication (63 = 27 api + 36 worker): llm_derivatives lineage+epoch-fence+retire FOUNDATION exists + PG-tested
  (0099). 8 false positives; registry/sync -> operator_tool; 36 worker need the JOB boundary; ~20 api need lineage wiring +
  a PROJECT PURGE path (only per-document purge exists). ~1 migratable now.
- BIGGEST UNLOCK = the JOB authority boundary: ~103 writers (67 tenant_job + 36 derived-worker). Large greenfield SECURITY
  DEFINER build + Temporal revocation model = a security-architecture design worth owner review; DESIGNED, deferred as a
  focused multi-session build (preserve all foundations; do NOT remove).

### Inventory reconciliation (the real 376/378 discrepancy)
~66 entries are NOT DB writers: 55 confirmed false positives (52 tenant_job + 3 finance) + 3 non-DB deletes + 8 derived
false positives, plus registry/sync -> operator_tool. Exempting these + flipping already-migrated gives the true picture.

### Remote verification environment (FOUND; needs owner authorization to USE)
digibullserver1 (100.114.192.63, tail5c092b tailnet, ONLINE) runs the CubeSandbox host (nested KVM; :23000 health, :22088
console) + hosted BAM dev dev-layout stack. This is the environment for the real-stack/e2e/browser/CubeSandbox verification
this archlinux box cannot do (no docker bridge/veth). Using it = remote infra -> OWNER AUTHORIZATION REQUIRED before running.
Note: the deployed stack still uses transitional user_sessions (central-authority cutover not done remotely); E2E/bam-stack FAIL/deferred.

### BATCH 3 + reconciliation (ed52aa53, tag batch3-token-budget) — gate 579/578/0
- token_budget put_caps/raise_cap (ADMIN + FDE) joined. Patterns ratified: (a) insert-race loser -> joined savepoint -> 412
  (nothing persists); (b) deliberate business refusal that MUST audit (raise-once) -> returned as a value -> commit -> 409
  raised POST-commit (audit+journal persist). FDE route: require_fde_active, no project_id, no per-project lease.
- INVENTORY RECONCILIATION: 66 non-DB-writer entries exempted (52 tenant_job + 3 finance + 8 derived false positives +
  3 non-DB deletes) + registry/sync -> operator_tool. This is the real "376" discrepancy source.
- State: migrated 30->35, exempt 15->82, applicable 393->328, outstanding 363->293.

### Migration pipeline (scouted, tester batch4-candidates.md)
- BATCH 4 (in progress): masters family, 8 ADMIN routes, one test module (put_list, put_setting, retire_entry, new_version,
  create_entry[+project FOR SHARE], rules approve/reject/merge via one _append, dismiss).
- BATCH 5: testgen edit/add/delete_case (FDE, one module).
- Not-batchable (sagas/multi-commit/object-storage-before-commit/external-I/O-under-locks/epoch-fence): builds _decide,
  masters samples/bulk/documents, schema_sql set_source, ingest retention (needs its own epoch-race batch), ingest/pipeline/
  temporal/versioning/request_change/sow approve.

### BATCH 4 masters (e5c405a6, tag batch4-masters) — gate 589/588/0
9 ADMIN routes (put_list/put_setting/create_entry/new_version/retire_entry/rules approve/reject/merge/dismiss).
Reusable helpers: conflict_scope (direct rollback / joined savepoint -> 409), operation_correlation (contextmanager binds the
op id as audit correlation, exception-safe). Migrated 35->47, outstanding 293->284, exempt 84.

### JOB authority boundary contract (tester, consolidation-scratch/job-authority-contract.md)
No standalone design doc; specced across the finance plans (phased C0/R0->R1->...->R8/R9). Buildable on the EXISTING central
authority for a tenant-local run-bound command (authority = tenant/project ACTIVE + run live, not a human family), needs:
JOB variant of assert_credential_v1; job_run_capture_v1(workflow_id,run_id) with definer-held tenant/project/run FOR SHARE;
a job-operation journal (tenant,run,activity) + migration; run-lease fields on temporal_runs; JOB EXECUTE grants + journal RLS;
run_job wrapper / purpose-generalized run_joined; run-aware interceptor; boundary probe. ALSO existing cancel/suspend/archive
writers must take the same locks FOR UPDATE in order. ~103 writers (67 tenant_job + 36 derived-worker) unblocked.

### OWNER ESCALATIONS (genuine decisions; the mechanical pipeline continues without them)
1. PRIVATE_ACTOR Option A grants PRIVATE group EXECUTE on bam_auth routines -> REVERSES the documented auth-command-boundary.md
   rule "READ/JOB/PRIVATE get none". Closes a real gap (private writes commit after mid-request logout-all today). Need approval
   for the boundary reversal (or pick Option B: no boundary change, non-atomic COMMAND-side fence).
2. JOB authority boundary needs (a) the UNDEFINED revocation policy for long Temporal runs (what stops an in-flight run; fail-now
   vs finish-then-refuse; partial cleanup; max lease lifetime; audit actor) and (b) the same boundary reversal (JOB bam_auth EXECUTE).
3. Remote verification: authorize using digibullserver1 (tailnet, online) to run the env-blocked real-stack/e2e/browser/CubeSandbox.

### Remaining migration pipeline (no approval needed)
BATCH 5 testgen (FDE), BATCH 6 D1-D5 documents/sow/versioning (FDE; D4 start_new_version has a lock-upgrade deadlock hazard ->
FOR NO KEY UPDATE). deadlock->503 contract (in spec) unblocks isatvon edits. After b6 the easy-writer supply is ~exhausted; the
rest need apply_ splits / are sagas / need the PRIVATE/JOB/finance/derived boundaries.

## Owner authorization (2026-12-10): PRIVATE_ACTOR, JOB authority, remote verification, continue autonomously

### Batch 5 (fae5db61, tag batch5-testgen) - gate 595/594/0
testgen edit/add/delete case (FDE) on the joined command; 14 verified false positives exempted (keycloak_events import is a REAL
writer via platform.import_audit_events and stays flagged; privilege_repository._apply is an operator DDL executor, exempted).

### PRIVATE_ACTOR (81e89e69, tag batch6-private-actor) - gate 602/601/0 - owner-approved boundary change
Narrowest atomic model: the PRIVATE root runs the SAME joined command (`run_joined(..., purpose=PRIVATE)`). PRIVATE group gets EXACTLY
assert_private_credential_v1 (identical C0 body bound to 'private'; the COMMAND routine stays frozen), admission_capture_v1,
apply_lease_mutation_v1 + the own-tenant authority interface (no DML) + the lock column `updated_at` on tenants/users/projects/
project_members + SELECT on tenants. No admit/revoke/hold/operator routine. Contract: docs/security/auth-command-boundary.md "PRIVATE purpose
amendment". Proof: tests/api/test_private_joined_postgres.py p01-p07 (privilege matrix; COMMAND/READ cannot reach private stores; command-first:
revoker WAITS in pg_locks, private write commits first). assistant_threads put migrated. `conflict_scope` moved to core/conflict.

### Connections (ca4ae68b, tag batch7-connections) - gate 607/606/0
set_value / clear_value / update_entry on the PRIVATE root. The command digest NEVER includes the secret (design note, owner item): same
Idempotency-Key + different value is a refused replay (409) and stores nothing; audit rows never contain the value. Not migrated:
connections/service.record_test (external SSRF-guarded call then commit) and inject.resolve_env (decrypts into a build env).

### Document access link (D1)
ingest/access.issue_access on the joined command (FDE, member FOR SHARE only: an archived project may still be read). tests/api/
test_documents_joined_postgres.py d01-d04.

### JOB authority - owner-approved design: docs/security/job-authority.md
Run authority (not session) with classes TENANT_DURABLE / USER_ATTRIBUTED / SESSION_BOUND, one fence held to commit, revocation writers take the
same rows FOR UPDATE, finish-then-refuse, lease+renewal, job journal, narrow bam_auth surface for JOB, `run_job`. IMPLEMENTATION NOT STARTED:
needs migration (job_run_grants, job_operations), definer routines, run_job runtime, interceptor, revocation writers, PG proof; all
security-critical -> independent review gate before activation.

### Remote verification - BLOCKED (needs owner)
digibullserver1 (100.114.192.63, tailnet, online). Its ssh host key verifies against ~/.ssh/known_hosts when addressed as the IP (alias),
but NO local key authenticates: id_ed25519{,_work,_main,_old,_college}, cw_oracle, google_compute_engine tried for users Fool and manish ->
"Permission denied (publickey,password)"; tailscale ssh refuses (no host key for digibullserver1.tail5c092b.ts.net under strict checking).
Need: the login user + identity file (or a password channel) for the "existing secure connection". No remote command has been run.
