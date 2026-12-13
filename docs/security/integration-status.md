# Integration status — authoritative baseline `integration/local-20261211`

Owner: substitute integration owner (a37f03). Baseline tip: **`e3e2a40a`** (single Alembic head **`0114`**, full
PG security gate **917 passed / 0 failed** on the equivalent consolidate branch). Method for every consolidation:
scratch branch off the baseline → resolve → reconcile migrations to one head → targeted tests + full PG security
gate → fast-forward. Local only; no remote push.

## Frontend track (Codex 473416) — reconciliation pending (a37f03, 2026-12-13)
`frontend/reconcile-473416`: **13 commits, ALL client-only** (invitation lifecycle + public acceptance, admin-invite via secure account approval, notification workflows, workspace reauthorization, export/download, document scan version-binding, session expiry distinction, token-limit/budget). No `server/*.py` changes — clean to reconcile. Tester-FIXTURE-verified (262a6c), NOT live-stack. **PLAN: FF after the tester's LIVE browser journey passes** (owner requires live-browser verification before complete). Codex gaps resolved: (a) super-admin stays on the admin client (azp=sbam-admin per SF-F2); a distinct super-admin portal is a non-blocking owner hardening option; (b) SMTP config/status + provisioning-op status GET = backend contracts routed to the builder (operator/tenant+actor-scoped, concealed-404, no secret leak). Classification flags (518a07 research) ruled: llm invalidate→joined; notifications read_all/read_one→joined (mark_read exempt-primitive after); email _deliver→external_effect_saga; registry upsert→restricted_identity.

## Consolidation 2026-12-13 (a37f03, post-quota): 3 branches landed → baseline `673293a5`
- **ui-status-endpoints** (`a8f63be1`, clean FF): the two UI backend endpoints — `GET /admin/provisioning-operations/{id}` (admin, same-tenant, `no-store`, concealed-404, ids/state only) + `GET /admin/smtp/status` (super_admin, env-presence flags only, no secret); the **SQLite `ddl_if(postgresql)` regression fix** (the A6/0115 `~` regex CHECKs were silently breaking the RBAC matrix/idor on SQLite create_all — PG gate didn't run them; migrations still enforce them); + the 6 pre-existing non-PG failures fixed (ADR 0055→0060 dup, e4_1 stale assertion).
- **smtp-health** (`efa071d3`, clean FF, RED-APPROVED): `bam_platform.smtp_health_v1` — operator-authorized in-SQL, STABLE SECURITY DEFINER, EXECUTE operator-login-only, owner reads only email_outbox delivery-state cols, `last_error` sanitized to an allowlisted `kind:reason` class (raw text never leaves). PG fa09-10.
- **tenant_job B build/certify batch** (`1ec5bef1`, cherry-picked): 52 restricted_identity Bar-2 under `run_fenced`/`fenced_rerun` (SF-F5 fixed+verified; fenced_rerun = tenant-confined rolled-back replay read) + 1 exempt (schema_sql scratch) + 2 applyable-exempt primitives (builds/certifications .record). **Backlog 193→158.** Builder PG 932/0; tester Bar-2 + per-stage green.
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
- **Writer reconciliation (item 4, `scripts/writer_inventory.py`): inventory CLEAN — 459 discovered == 459 in `writers.json`, no undeclared/unknown unguarded writes.** The `--check` exit=1 is the KNOWN **267 unmigrated** writers (the write-authority migration backlog), not hidden gaps. Security-critical unmigrated subset to prioritize: authority 9, privileged_admin 44, financial 7, customer_command 38 (plus tenant_job 82, derived_publication 56). Migrating these is the bulk of the remaining write-enforcement architecture (in-progress across the builder tracks; b1-account already migrated the account-lifecycle writers to `joined`).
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
