# Integration status — authoritative baseline `integration/local-20261211`

Owner: substitute integration owner. Baseline tip: `142fa220` (single Alembic head `0112`, full PG security
gate 866 passed). Method for every consolidation: scratch branch off the baseline → resolve → reconcile
migrations to one head → targeted tests + full PG security gate → fast-forward. Local only; no remote push.

## Consolidated
- **b1-account** (account lifecycle, Phase C, tenant-scope grants 0110, C4 relay + SF-12, approval executor,
  C4b lineage 0111/0112) → `e2815ce3`. 10 conflicts resolved to the reviewed superset; gate 866.
- **SF-13 enforcement + secure-default + fail-closed** → `0f6aa01c`/`9ed28989`.
- **b2-sow-work** (`be78a119`, PG acceptance for set_source on the joined command) → `142fa220`. 1 unique
  commit, verified green against the baseline (5 passed), FF.

## Reconciliation of remaining branches (vs baseline, read-only)
| Branch | unique(+) | migration | note |
|---|---|---|---|
| ga-publish-wip | 0 | none | **Fully subsumed** (all 12 commits patch-equivalent). Nothing to merge; close. |
| chore/* (8 branches) | 15-21 each | `0107_code_attempt_manifest_fk` | All built on `origin/dev`; their shared stack IS origin/dev's unmerged commits. Consolidate via origin/dev (below), then each branch's individual top. |
| **origin/dev** | **23** | `0107_code_attempt_manifest_fk` (collision) | **HIGH PRIORITY: carries security fix #1503 (R-F1-003/004 legacy runtime role boundary, lease routine drift, column-level INSERT gap), CVE fix #1504 (orjson→meteorjson), worker fixes #1505/#1506, the code_attempts FK #1500 — all MISSING from the baseline.** |
| feat/f1-central-authority | 70 | `0106_job_run_authority` (collision) | Massive, diverged; central-authority line. Needs per-commit triage; much may be workspace/infra/docs. Last, careful. |

## origin/dev consolidation — assessed, NOT yet done (needs careful resolution)
Trial merge: only **3 conflicts** + the 0107 renumber. But the conflicts are in the **production authority
boundary** and are semantically significant, not mechanical:
- `identity/production_boundary.py` (3 hunks): baseline checks authority-routine drift via the routine
  registry (`DRIFT_QUERY`, requires `apply_lease_mutation_v1`/`admission_capture_v1`); origin/dev's #1503 fix
  uses opaque `CustomerAdapterUnavailableError(_REFUSED)` (don't leak the refusal reason) and checks lease-body
  drift via `auth_lease_sql.lease_body_matches`. A correct resolution must keep BOTH security properties
  (opaque errors AND the full drift coverage) — resolving wrong could weaken the production boundary.
- `tenancy/activate_routing.py` (3 hunks), `tests/integration/test_legacy_runtime_revoke_pg.py` (1 hunk).
- Migration: renumber `0107_code_attempt_manifest_fk` → `0113_code_attempt_manifest_fk`, down_revision
  `0112_embedding_cache_scope`, single head; confirm `code_attempts`/`sub_skill_manifests` exist in baseline.

**Plan:** coordinate the production_boundary resolution with the #1503 author (the union of both security
intents), then scratch-merge origin/dev with that resolution + the 0113 renumber, gate, FF. This single
consolidation also collapses the 8 chore branches to their individual tops. The CVE fix #1504 is independent
and could be cherry-picked in isolation if urgent.
