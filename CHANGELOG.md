# Changelog

Notable repo-level changes that are not tied to a release. Newest first.

## Unreleased

### Workers
- `commit_register` reuses one Bifrost registry `httpx.Client` per worker process (`shared_registry`) instead of building one per
  register that was never closed. A missing `BIFROST_SETUP_TOKEN` still raises the retryable `RegistryUnavailable` and caches nothing.
- Event-loop and shutdown hygiene in worker activities: `ast_gate.run` and `start_waiting_ingestions` ran a blocking SQLAlchemy
  read directly in an `async def` activity; both now do it in `asyncio.to_thread`. `knowledge/build._heartbeating` cancelled its
  heartbeat task but never awaited it; it now awaits (suppressed) after cancel. `cognee_backend` wrote file bytes synchronously
  inside an async method; moved to a thread. `staging/egress_proxy._pipe` caught `asyncio.CancelledError` alongside
  `ConnectionError` and discarded it, which stopped a cancelled task from ever finishing cancellation; only `ConnectionError` is
  swallowed now. `bootstrap._serve_workers` cancelled worker tasks on shutdown but never awaited them, so cleanup could still be
  in flight at process exit; it now gathers them first.

### Deploy
- Deploy secrets are readable by the non-root services again. Compose ignores per-secret `uid`/`gid`/`mode` outside Swarm, so the deploy
  overlay's per-secret ownership never applied (a rehearsal saw `api-migrate` fail). Secret files are now `root:<secrets group> 0440`
  (`SBAM_SECRETS_GID`, default 10100) and every service that mounts secrets gets that group through `group_add`; `scripts/check-secrets.sh`
  and compose-lint rule R8 enforce it. The Postgres container is the exception that a real isolated deployment exposed: the image drops to
  uid 70 with gosu, which resets supplementary groups, so `compose/postgres/prepare-tls.sh` (as root) copies the TLS key and cert to a
  postgres-owned tmpfs before the drop. `gen-tls.sh` now writes the TLS files as `root:<secrets group> 0440`. Existing VMs must `chgrp`/`chmod`
  their secret files once: `docs/runbooks/deploy.md`. Not verified here: a full release (only postgres, db-roles and api-migrate ran).

### Tests
- `sandbox-runner integration (e13_2)` is green again (#1494). The fixtures predated the tenant/project lineage foreign keys that
  PR #1488 added (a project for a tenant with no `tenants` row, code attempts with random sub-skill/workflow/dataset ids), so 44 of 64
  tests failed in setup. Test-only change: `a_sow` creates its tenant, the sandbox-run fixtures build real lineage, and the claim race
  runs four at a time because the `sbam` role is capped at 5 connections. One marked, temporary workaround remains in
  `test_e13_2_activity_stack.py` for a likely schema defect tracked in #1497 (`code_attempts.manifest_id` points at
  `workflow_manifests`, the code stores `sub_skill_manifests` ids); remove it when #1497 is fixed.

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
- Regression test locking the financial exposure classification (private authority, zero generic exposure) in the policy catalog.
- Postgres connection budget: explicit `max_connections=320` / `superuser_reserved_connections=5` (compose.yaml and the deploy overlay),
  per-role `CONNECTION LIMIT`s in `compose/postgres/roles.sh` (not for `temporal`: its pool use exceeded a cap of 45 in CI, so it stays uncapped until measured), explicit Keycloak (`KC_DB_POOL_MAX_SIZE`) and Temporal (`SQL_MAX_CONNS`)
  pool ceilings. `docs/runbooks/postgres-connection-budget.md` has the arithmetic; `make pg-budget`
  (`scripts/ci/pg_connection_budget.py`) re-derives it from compose and the code defaults; it runs in `make check` and CI.
  Needs a Postgres restart to apply; arithmetic only, not measured on a live server.
- `make pg-budget` modelled the API readiness engine as SQLAlchemy's 5 + 10 although `core/health.py` builds it 1 + 0 through `_probe_pool`
  (the checker only searched the `make_engine(...)` call text). It now follows the `**helper(...)` the call spreads and exits 2 instead of
  guessing when a pool argument is unresolvable or not an integer literal. Scenario A 242 -> 228, B 268 -> 254, C 208 -> 194; the running
  pools did not change. `max_connections` (320) and the role limits are left as they are (Temporal's peak is unmeasured). Runbook arithmetic updated.
- Each of the 6 workers now has its own `WORKER_DATABASE_POOL_SIZE`/`WORKER_DATABASE_MAX_OVERFLOW` (compose `*worker-env`
  anchor, default 5 + 10, unchanged for now), separate from the API's `DATABASE_POOL_SIZE`/`DATABASE_MAX_OVERFLOW`. Before
  this the worker block set no pool keys at all, so `make pg-budget` fell back to `workers/settings.py`'s defaults, which
  described the mirror engine (`workers/mirror.py`) but not the real one sized per the compose anchor; the checker now
  reads the anchor and flags a service that sets its own override (the budget models one pool for all 6 workers). Sizing
  the pool down (survey: ~4 + 2, workers run up to `ACTIVITY_THREADS=16` concurrent activities) is a follow-up once
  measured; not done here. `docs/runbooks/postgres-connection-budget.md` updated.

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
