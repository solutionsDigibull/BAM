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

