# Changelog

Notable repo-level changes that are not tied to a release. Newest first.

## Unreleased

### Tests
- `sandbox-runner integration (e13_2)` is green again (#1494). The fixtures predated the tenant/project lineage foreign keys that
  PR #1488 added (a project for a tenant with no `tenants` row, code attempts with random sub-skill/workflow/dataset ids), so 44 of 64
  tests failed in setup. Test-only change: `a_sow` creates its tenant, the sandbox-run fixtures build real lineage, and the claim race
<<<<<<< HEAD
  runs four at a time because the `sbam` role is capped at 5 connections. The temporary `workflow_manifests` row that stood in for the
  schema defect in #1497 is removed again (see Database).

### Engineering metadata
- Mandatory, removable engineering metadata layer. `docs/engineering/manifest.json` (schema `manifest.schema.json`) inventories the
  decision, handoff, ledger, ownership, changelog, plan and agent-rule records; `scripts/ci/engineering_metadata.py` checks it
  (`make metadata-check`, also run by `make standards`, pre-commit and the CI lint job), and a PR that changes `server/`, `compose/` or
  `client/src/` must change this file or carry the skip marker (`docs/engineering/README.md`). `make metadata-verify-removable` proves the
  removable records can be stripped (`strip --apply`) without touching the product. Rules: `docs/engineering/README.md`.

### Authentication and authorization
- JOB run authority foundation (migration `0106_job_run_authority`): `job_run_grants` and `job_operations` tables, the reviewed
  `bam_auth` job routines (`db/auth_job_sql.py`, `install_job_authority`) and their ORM models. Foundation only: the run runtime, the
  activity interceptor and the revocation writers are not written yet, and the Postgres security gate does not exercise these routines
  yet (no PG tests for them). Design: `docs/security/job-authority.md`.
- Not enforced by default: a plain migrate leaves `sbam_app` with full DML on the authority tables (migration 0068), so the central
  authority is not a security boundary until `revoke_legacy_runtime` has run. Routing-ready preconditions (all manual today): `docs/runbooks/deploy.md`.

### Database
- `code_attempts.manifest_id` now references `sub_skill_manifests` (migration `0107_code_attempt_manifest_fk`, #1497). 0090 had pointed
  `fk_code_attempts_manifest_scope` at `workflow_manifests`, but every writer (build wiring, compliance gate, reuse step) stores a
  `sub_skill_manifests` id, so a real build's insert failed unless a `workflow_manifests` row shared the id. The migration adds
  `uq_sub_skill_manifests_tenant_id_project_id_id` (`scope_key()` on `SubSkillManifest`) and re-creates the key validated: one small
  table, and the orphan scan runs first. A `manifest_id` with no `sub_skill_manifests` row in its tenant and project refuses the
  upgrade without repair (count only). Downgrade restores the old key NOT VALID, because rows written meanwhile hold ids the old
  target cannot validate. Proven on Postgres 16 (`tests/integration/test_1497_manifest_scope_db.py`).
- Regression test locking the financial exposure classification (private authority, zero generic exposure) in the policy catalog.
- Postgres connection budget: explicit `max_connections=320` / `superuser_reserved_connections=5` (compose.yaml and the deploy overlay),
  per-role `CONNECTION LIMIT`s in `compose/postgres/roles.sh` (not for `temporal`: its pool use exceeded a cap of 45 in CI, so it stays uncapped until measured), explicit Keycloak (`KC_DB_POOL_MAX_SIZE`) and Temporal (`SQL_MAX_CONNS`)
  pool ceilings. `docs/runbooks/postgres-connection-budget.md` has the arithmetic; `make pg-budget`
  (`scripts/ci/pg_connection_budget.py`) re-derives it from compose and the code defaults; it runs in `make check` and CI.
  Needs a Postgres restart to apply; arithmetic only, not measured on a live server.

### API
- Audit P1-4: no blocking database or file call runs on the event loop in an `async def` route any more. Held-patch accept/reject
  (`builds/router.py`), the repo-answer pending-question read, the SOW approval relay/redelivery reads and the storage readiness probe now
  run in worker threads; the request-scoped sessions of the Temporal-calling routes are closed in a thread too (`core/offload.py`).
  The staging proxy keeps one HTTP client per app (closed at shutdown, no cookie jar) instead of one per request.
  `tests/api/test_p1_4_*.py` stub the blocking step with a 0.3 s sleep and require `/health/live` to answer within 0.15 s.
  Verified on SQLite fakes only; not yet run against PostgreSQL or the pg security gate.

### Workspace
- One canonical BAM location. Scratch, evidence, recovery bundles and protected local state live in a gitignored, mode-0700
  `.workspace/` inside the checkout (recovery store, evidence, protected state, lifecycle-managed scratch); no permanent
  BAM directory may exist outside it.
- `docs/WORKSPACE-GOVERNANCE.md` rewritten; `AGENTS.md` "Workspace boundary"; `scripts/ops/workspace.sh` (audit / new-tmp / reap)
  with a daily systemd timer; `.claude/hooks/guard-workspace.mjs` blocks `git clean -x`, out-of-root worktrees and second clones;
  `make workspace-audit` / `workspace-reap`. `scripts/ci/pg_security_gate.sh` now writes evidence to `.workspace/evidence/pg-gate/`.
  The audit also flags unbounded ACTIVE agent automations that mention BAM.

### Tooling
- Adopted the `modern-web-guidance` agent skill for `client/` work (#1121), **pin-only**.
  - Source: `GoogleChrome/modern-web-guidance` @ `2b4aa13a72dd47cd135b06ce5abfccd92e19b24f`
    (pinned in `skills-lock.json`); CLI `modern-web-guidance@1.0.2`; skill version `2026_11_16-268fb9ea`.
  - Only `SKILL.md` is committed (`.agents/skills/modern-web-guidance/`, symlinked into `.claude/skills/`). The guides are fetched on demand
    by the pinned `npx -y modern-web-guidance@latest ... --skill-version 2026_11_16-268fb9ea`, not vendored (nothing reads them; avoids drift).
    `guides/` is git-ignored so a re-install does not re-vendor them.
  - Baseline target: **Baseline Widely available** (see `AGENTS.md`). `volatile-features` and `origin-trials` are not enabled.
  - Telemetry: the tool reports anonymous usage; set `DISABLE_TELEMETRY=1` in your shell to opt out.
