# Changelog

Notable repo-level changes that are not tied to a release. Newest first.

## Unreleased

- `harden_realm.py` (the staging/production realm-hardening tool) gains `--email-verified-only`/
  `--apply-email-verified`, reconciling an existing realm's `email` client scope the same way it
  already reconciles `auth_time` -- closing the gap where only the dev-only `seed.sh` could repair
  this drift (#1564).
- Keycloak startup now reconciles the `email_verified` mapper on existing realms, restoring the verified-account claim used by invitation acceptance (#1567).
- Workspace selection is enabled by default; startup provisions the signed workspace-context key and fails closed when workspace configuration is unavailable (#1568).

- Login continuation carries a validated username hint into the correct portal and explains the
  additional sign-in step; accounts without workspace roles receive actionable guidance (#1561).
- Documented why the WrongPortal branch in `client/src/auth.ts` is currently unreachable under the
  role allowlist, and why it must stay aligned with future role additions (#1565).

### Authentication and authorization (AUTH-02)
- The no-tenant landing screen (`project-state.ts` `NO_TENANT`) now tells the user to sign out and sign in again, since
  that is the only thing that resolves it while workspace selection (AUTH-01) ships off by default - the "Choose a
  workspace" link alone 404s and bounces back to the same screen in that configuration. Message only, no behavior change.

### Reconciliation 2026-12-15 (`integration/local-20261211` into `dev`, PR #1556, head `9fee3391`)
Overview and the verified/disabled/unverified split: `docs/RELEASE-2026-12-15.md`. Not a production-readiness claim.
- Identity: one workspace picker (the FDE portal no longer requests the Keycloak `organization` scope, ADR 0053); logout-all
  refuses instead of returning a false 204; super-admin routes need a row in the new `super_admin_grants` allow-list
  (ADR 0049, migration `0123`; the table starts empty, so every super-admin is refused until an operator is added);
  notifications `read_all`/`read_one` accept any signed-in customer (`SessionRole.ANY`).
- SOW: approval is refused (409 `SOW_STALE`) when a grounding document was deleted. `SowOverview.sources_changed` lists up
  to 50 such documents, and the SOW screen shows a warning banner while the list is non-empty. Clarification questions are
  wired end to end and their answers survive a resumed regenerate.
- Run authority: more worker writes run fenced under run-lease authority (`knowledge/verify.py::_store`, the judge's
  `record_run`, per-round `PurgeDeleted`, document downloads, every Cognee write). The ingest retention purge schedule is unchanged. The HTTP `erase_user` route stays unbuilt (CLI only).
- Migrations: head is `0123_super_admin_grants`. `0108_knowledge_verification` (upstream) and the local `0121` chain are
  joined by the no-op merge revision `0122_merge_dev_reconciliation`. Details in `docs/security/migration-compatibility.md`.
- Tooling: the writers register now has 557 entries (35 still `unmigrated`, including 2 known-accepted legacy-path-only `customer_command` entries; see the release doc); `ruff check .` and
  `black --check .` pass repo-wide, and `tests/**` ignores `F401`/`F811` in `pyproject.toml`.
- Email domain policy (P3): `POST /admin/org/email-policy/impact-preview` evaluates an unsaved draft against the current
  membership so an admin can see the lockout/impact count before saving (tenant-admin only, no step-up - a pure read).
  SMTP status now requires the ingest worker's own published evidence (`MailConfigurationSnapshot`) and fails closed
  (503) instead of falling back to the API process's own `SBAM_SMTP_*` env vars when none has been published.

### Tests
- The shared-budget burst test (A-08) pins its clock. A burst across a wall-clock minute boundary can admit twice the limit by design, which made the exact-limit assertion flaky on CI.

### Uploads
- The FDE upload dialog (Add files > Bulk upload / Choose folder / Upload zip) has a real, labelled file input in the
  page ("Choose files to upload" and so on). Browse and the drop zone use it, so assistive tech gets a named control and
  an acceptance script can attach files with `setInputFiles`. Before, Browse clicked an input that was never on the page.

### Admin portal
- Users & Roles lists the tenant's invitations (DIG-40, #1545): email, roles, sent, expires and status (Pending,
  Accepted, Expired, Revoked), with Resend and Revoke for a pending one. Invite user now creates an invitation
  (`POST /admin/invitations`, an email with an accept link), so a new invite appears in the list.

### CI
- Shared self-hosted CI service (ADR 0058): `ops/ci` (controller, `ci-vmctl` privileged helper, nftables egress
  filter, systemd units, installer, acceptance suite) boots one ephemeral, isolated KVM VM per queued job from a
  read-only golden image. Seven stable jobs (`lint`, `secret-scan`, `hadolint`, `dependency-audit`, `bandit`,
  `contract-drift`, `temporal-replay`) now name a runner profile (`sbam-ci-xs`/`sbam-ci-s`) in `runs-on`, and run
  self-hosted only when the repository variable `CI_SELF_HOSTED` is `true` and the run is not from a fork;
  otherwise `ubuntu-latest` exactly as before. `CI_SELF_HOSTED` stays unset, so merging this changes no routing.
  Fork/untrusted boundary: `docs/ci-fork-security-review.md` (two layers the owner must still confirm from
  GitHub's org settings before activation: `L1` fork-workflow approval, `L7` an org-scoped runner group).
  HostCap (ADR 0059) is the host-wide capacity governor (`ops/capacity/hostcap.py`): one dynamic pool, leases,
  floors, shadow-first adoption, so the CI VMs and other host workloads never oversubscribe memory together.
  Everything else (`unit`, `api`, `compose-smoke`, `rbac-idor`, `types`, image jobs, release, deploy, playwright,
  sandbox-runner) stays hosted, unchanged.

### Ops
- Shared CubeSandbox host, server-side work from the hosted BAM box, now in dev: access gateway with hashed-token auth,
  per-run egress evidence service, template channels, release installer and manifest, reboot recovery and acceptance
  scripts, restic backups and node_exporter metrics. ADRs for this work are 0055 (shared host), 0056 (testing-server
  evaluation) and 0057 (portability); 0052-0054 belong to other decisions. The host script is allowlisted at the
  `scripts/` root as the operator entry point.
### Developer experience
- `make map` (`scripts/dev/map.py`): a one-screen map of every `server/api` and `server/workers`
  module, read straight from its `__init__.py`'s own docstring — one command instead of grepping or
  re-exploring the tree each session. `--stale` flags a module whose docstring still says "stub(s)";
  a name/text filter narrows to one area (`make map ARGS=ingest`). Running `--stale` found 6 worker
  modules (`build`, `certify`, `ingest`, `isatvon`, `knowledge`, `sow`) whose docstrings still claimed
  "stubs until they land" despite being fully built (2,100-14,100 lines each) — fixed alongside the
  tool, since leaving a known-false claim in place after writing the tool to find it would defeat the
  point.
### Performance
- The Keycloak auth host (`{$SBAM_AUTH_HOST}` site in `compose/proxy/Caddyfile`) now compresses responses with `encode zstd gzip` (PERF-01, #1556/#1562). Its login and account HTML, CSS and JS were served uncompressed; the portal host was already compressed by Next.js and is unchanged.
- `scripts/perf/`: two reusable, offline benchmarks measuring patterns already fixed elsewhere rather
  than asserting their benefit. `bench_event_loop_blocking.py` (stdlib only) shows a blocking call made
  directly inside an `async def` activity delivers 0 heartbeat ticks across the whole block (one gap
  for the entire duration), vs. the expected ~10ms cadence via `asyncio.to_thread` — the pattern behind
  the event-loop-hygiene fixes in `ast_gate.py`/`start_waiting.py`/`cognee_backend.py`.
  `bench_http_client_reuse.py` (needs `httpx`, run from `server/`'s venv) shows building a new
  `httpx.Client` per call costs ~3.6us/call in construction/teardown alone (before any request),
  vs. amortized-to-zero for a client shared per worker process — the pattern behind `shared_client()`/
  `shared_registry()`. Results and usage: `docs/runbooks/perf-benchmarks.md`.
- A third: `bench_storage_backend_cache.py` (needs `boto3`, run from `server/`'s venv) shows building
  a new boto3 S3 client per call costs ~2.5ms/call in construction alone, vs. amortized-to-zero for a
  client cached per worker process (a ~220-280x difference in this measurement) — the pattern behind
  the `@lru_cache(maxsize=1)` wrapper now on every activity-level storage-backend factory. Written
  after a reconciliation-session audit of all ~28 `make_backend(` call sites found 24 already cache it
  (mostly this pattern) and the 4 that don't are each a non-issue (app-lifespan cache, a one-shot CLI
  script, a locked module singleton, or a once-a-day sweep where the cost is negligible).
- `knowledge/bundle.py`'s `build_bundle` activity called `okf.build_parts`/`manifest`/`validate`/
  `anchor_check` directly inline, unlike the DB/storage calls in the same function which already go
  through `asyncio.to_thread` — CPU-bound work (over every document, chunk and entity in the
  project's knowledge graph; `anchor_check` alone runs a regex over up to 2,000,000 characters per
  document) running straight on the event loop, blocking every other concurrent activity on the
  worker process for the duration. Extracted into one `_assemble()` function and moved it behind a
  single `to_thread` call (one thread hop instead of inline execution, not four separate hops for
  what is fundamentally one synchronous computation pipeline). No behavior change: 27 relevant tests
  pass (`test_okf_bundle.py`, `test_knowledge_stage.py`), 147 pass across the broader `knowledge`
  test set. Also removed `KnowledgeVersionRepository.latest()`, a dead method with no caller anywhere
  in the repo. Found via a `knowledge/` module survey (mandate 6: a Haiku subagent's read over 19
  files, personally re-verified before acting — traced `build_bundle`'s existing `to_thread` calls to
  confirm this really was the one gap, not a deliberate split).
- `test/testgen.py`'s `GenerateTests.run` activity called `SqlDatasetStore.newest`/`fits`/
  `refresh_mocks`/`record` directly inline — each opens its own DB session, and `record`/
  `refresh_mocks` also write files through `StorageBackend` (up to 5 MiB per FILE reference) — unlike
  the sibling activities in the same module (`promptfoo_suite.py`, `input_format.py`), which already
  wrap their blocking work in `asyncio.to_thread`. Wrapped each call individually (the branches
  between them each need a prior `await`, so one combined call wasn't possible the way
  `knowledge/bundle.py`'s was), preserving the original short-circuit `edited_by_fde or fits(...)`
  check so `fits()` is still skipped whenever the dataset was FDE-edited. No behavior change: 971
  tests pass across `testgen`/`testruns`/E13 (`test_e13_4_testgen.py` and the rest of the module's
  suite). Also removed `DatasetRepository.of_sub_skill`, a dead method with no caller anywhere in the
  repo (verified: every other `.of_sub_skill(` call site in the repo is a different repository class
  — `CodeAttemptRepository`, `SubSkillEditRepository` or `TestRunRepository` — not this one). Found
  via a `testgen`/`test`/`testruns` module survey (mandate 6: a Haiku subagent's read over 26 files).
  Also investigated from the same survey, a real but larger gap left for a dedicated future PR: the
  #704 seed-SQL re-ask loop (`check_output`, called from `generate`'s `validate=`) only checks for an
  unknown table/column (`seed_check.problems`) — it never calls `seed_fit.statement_errors`, which
  already implements the NOT-NULL-violation and missing-required-column checks the module's own
  top-of-file docstring describes as part of #704. A first-time-generated case that writes NULL into
  a NOT NULL column (or omits one) is not caught until the sandbox refuses the whole dataset
  (`DATASET_INVALID`) or, on a later correction, `SqlDatasetStore.fits()` triggers a full
  regenerate-and-store cycle — not an immediate in-loop re-ask with the column and its rule, the way
  the docstring describes. Wiring `seed_fit.statement_errors` into `check_output` is a bigger, riskier
  change (new re-ask message formatting, new tests mirroring the existing seed-table/column re-ask
  tests) than this round's other fixes, so it was left for its own PR rather than folded in here.
- `evals/repository.py`'s `EvalRunRepository.latest_per_sub_skill` (the data behind `GET
  /admin/evals`, one suite per project) found each Sub-Skill's newest run by taking the tenant's
  5000 most-recent-by-date rows (across every project) and keeping the first row seen per
  `sub_skill_id`. A Sub-Skill whose own newest run doesn't rank in that single, tenant-wide top-5000
  window — because other Sub-Skills have produced enough more-recent runs — silently disappeared
  from the suite entirely, including any `FAIL` it was carrying, understating the suite's real
  totals and status with no error or indication. Replaced the global date-ordered `LIMIT` with a
  `row_number() OVER (PARTITION BY sub_skill_id ORDER BY id DESC)` window (the same idiom
  `TestRunRepository.latest_of_sub_skills` already uses for a known id list, applied here with no
  id list needed), so every Sub-Skill with at least one run is represented by its own newest one,
  independent of how much history the rest of the tenant has. New regression test personally
  confirmed to fail on the pre-fix code (reproduced with a monkeypatched, small threshold standing
  in for the real 5000, since reproducing the bug at its literal scale isn't practical in a unit
  test) before the fix was applied. No other behavior change: 6 tests pass in the evals API suite,
  938 across the broader evals/testruns/testgen test set. Found via a five-module survey
  (`admin_licenses`/`admin_settings`/`evals`/`exports`/`artifacts`, mandate 6: a Haiku subagent's
  read over 22 files, personally re-verified before acting). The same survey found no tenant-scoping
  gap, no `StorageBackend` bypass and no frozen-version-immutability bypass across any of the five
  modules; a lower-confidence lost-update window in two admin modules' GET-then-PUT pattern, and
  near-total duplication between `admin_licenses` and `admin_settings` (service, repository, model
  and router files that differ only in names), are left for a future pass.

### Engineering metadata
- Four more verbs on `scripts/ci/engineering_metadata.py`, alongside the existing `check`/`strip`/
  `verify-removable`: `inspect PATH` (one artifact's full row, whether it exists, its validator's
  current result — one command instead of re-deriving this by hand each session), `search TERM` (rows
  whose path/kind/owner/update_when/validate mention TERM), `update PATH --field F --value V` (changes
  one field, refusing a value `check` would then reject and refusing to weaken a core artifact), and
  `regenerate` (re-sorts/re-formats the manifest, changing no value; idempotent). `docs/engineering/
  README.md` documents them. No schema or behavior change to `check`/`strip`/`verify-removable`.
- New, finer-grained layer: first-party **component** metadata (purpose, planned architecture,
  dependencies, last-verified commit/date, short decision notes, unfinished work) — a different shape
  from the governance-artifact rows above (a whole file or directory like `AGENTS.md`), covering a
  source component instead. `docs/engineering/components.json` (schema: `components.schema.json`),
  `scripts/ci/component_metadata.py` (`check`/`search`/`show`/`update`/`regenerate`/`remove`,
  importing the existing `validate_schema` from `engineering_metadata.py` rather than a second copy of
  it), wired into `make components-check`, `make standards`, pre-commit and CI the same way the
  manifest layer is. `docs/engineering/README.md` "Components" section documents it. Seeded with one
  real entry (`ingest/stage_support.py`, this session's own dedup) rather than a one-time pass over
  the whole tree — not every component needs tracking, and `check` validates what is tracked, not
  universal coverage. 17 new tests (`tests/unit/test_component_metadata.py`); the existing engineering
  metadata layer is unaffected (82 relevant tests pass across both).
### Workers
- Deduplicated the `Schedule(...)` builder repeated, byte-for-byte except for the workflow/id/queue/
  interval constants, across 6 recurring worker jobs: the "every N" relay shape in
  `email_relay/relay.py`, `identity/idp_sync_relay.py`, `sow/approval_relay.py`, and the "once a day
  at HH:MM UTC" sweep shape in `llm/derivative_sweep.py`, `ingest/derived_sweep.py`,
  `identity/housekeeping.py`. New `schedules.interval_schedule`/`schedules.daily_schedule` (next to
  the module's existing `ensure_schedule`); each module's own `relay_schedule`/`sweep_schedule`
  (kept — tests import and call them directly) now delegates to the shared builder instead of
  repeating it. No behavior change (verified `ScheduleCalendarSpec`'s own default for an omitted
  `minute` is `[ScheduleRange(0)]`, matching what the two hour-only sweeps relied on implicitly); 49
  relevant tests pass, full `tests/unit tests/contract tests/temporal` suite unaffected.
- Deduplicated the "record a build stage's failure" audit writer repeated, byte-for-byte except for
  the entity/action constants, across `build/image_stage.py`, `build/server_stage.py` and
  `build/ui_stage.py`'s `failed()` methods: hash `(error.code, str(error))` into a digest, key an
  idempotent `<entity>_failed` audit row on it (so a Temporal retry after an already-recorded
  failure never writes a second row), store `{"code", "message"[:300]}`. New
  `build/audit_failure.py`'s `record_build_failure()`; each stage's `failed()` is now a one-line
  delegation. `ui_stage.py`'s separate `compile_failed()` was left alone — it adds a `log` field and
  uses a different key shape, so it is not the same method with extra steps. No behavior change; 79
  relevant tests pass (`test_wg20_ui_stage.py`, `test_wg29_image_build.py`,
  `test_wg28_attach_and_server.py`, `test_wg39_replay_scope.py`, `test_llm_mock_codegen.py`,
  `test_project_pipeline.py`).
- Deduplicated the tar-reading block in `build/server_stage.py`'s private `_read_tar` and
  `build/repo_attach.py`'s `read_tree`: byte-for-byte identical logic (open, iterate members, skip
  non-files, read the rest into a `path -> bytes` map). `repo_attach.py` now exposes it as `read_tar`
  (alongside the `read_tree` it already shared with `server_stage.py`, which already imported from
  it), and `server_stage.py` calls that instead of its own copy. `gates/ast_checks.py`'s
  `read_bundle` (byte/entry/name limits and a hash check, over an attacker-reachable bundle) stays
  separate — it is not the same thing with extra steps, it is a different, hardened reader. No
  behavior change; 61 relevant tests pass.
- Dead-code cleanup in `server/workers/sbam_workers/`: no behavior change. Removed `BundleInvalid`
  (`knowledge/okf.py`), an exception class never raised or caught anywhere; `configure()`/`_storage`
  in `ingest/derived_sweep.py`, a test-injection seam the one test exercising that module never calls
  (it overrides the Temporal activity directly instead); and an unused `log = logging.getLogger(...)`
  module logger (with its now-unused `import logging`) in `ingest/ocr.py`, `ingest/masters_scan.py`,
  `ingest/master_documents.py` and `ingest/attachments.py`; and four unreferenced build-pipeline
  helpers superseded by other code or never wired up: `codegen/allowlist.py`'s `codes()`, `codegen/
  params.py`'s `_SCALARS`, `gates/static_tools.py`'s `CONFIGS`, and `gates/ast_rules.py`'s `CODES`
  (the live registry is `gates/ast_checks.py`'s own `CODES`).
- `commit_register` reuses one Bifrost registry `httpx.Client` per worker process (`shared_registry`) instead of building one per
  register that was never closed. A missing `BIFROST_SETUP_TOKEN` still raises the retryable `RegistryUnavailable` and caches nothing.
- Event-loop and shutdown hygiene in worker activities: `ast_gate.run` and `start_waiting_ingestions` ran a blocking SQLAlchemy
  read directly in an `async def` activity; both now do it in `asyncio.to_thread`. `knowledge/build._heartbeating` cancelled its
  heartbeat task but never awaited it; it now awaits (suppressed) after cancel. `cognee_backend` wrote file bytes synchronously
  inside an async method; moved to a thread. `staging/egress_proxy._pipe` caught `asyncio.CancelledError` alongside
  `ConnectionError` and discarded it, which stopped a cancelled task from ever finishing cancellation; only `ConnectionError` is
  swallowed now. `bootstrap._serve_workers` cancelled worker tasks on shutdown but never awaited them, so cleanup could still be
  in flight at process exit; it now gathers them first.
- `sandbox/egress.py`'s `HttpEgressReader` built a new `httpx.AsyncClient` on every call to the sandbox host's egress API
  (checked after every certifying sandbox test). New `sandbox/http.py` keyed by event loop, same pattern as `llm/http.py`'s
  shared Bifrost client, kept separate since it talks to an unrelated endpoint and its own timeout/limits should never drift
  with the LLM path's. No behavior change; 225 relevant tests pass.
- `isatvon/macros.py`'s `_failed` and its success path loaded the `Workflow` row, mutated
  `error_reason` on it, and committed — an ORM update tied to the row's optimistic-lock version.
  `isatvon/sub_skills.py`'s own `_failed` already avoids this (its docstring: "Macro Skills fail in
  parallel and must not trip over the Workflow's row version") by calling
  `WorkflowRepository.set_error_reason`, a plain `UPDATE` with no row-version check. `macros.py` now
  does the same. No behavior change in the single-writer case; existing tests already assert both
  the clear-on-success and set-on-failure paths (25 tests pass).
- `certify/workflow.py` and `certify/reuse_step.py` built a new storage backend (an S3-mode boto3
  client, per call) on every `certify_macros`/`validate_workflow`/`certify_workflow`/
  `reuse_certifications` activity invocation. Both now cache it with `@lru_cache(maxsize=1)`, the
  same established pattern `ingest/parsing.py`'s `_deps()` and `repo_fetch/activity.py`'s `_storage()`
  already use. No behavior change; 114 relevant tests pass.
- Deduplicated the run-mirror-then-notify sequence repeated at the end of 4 standalone workflows
  (`build/change_note_workflow.py`, `commit/workflow.py`, `ingest/masters_scan_workflow.py`,
  `knowledge/rebuild.py`): each ran near-identical inline code to mirror its run state into the
  run-status table and dispatch the completion notification. Extracted into `run_status.py`; all 4
  workflows call it instead of repeating it. No behavior change; full `tests/unit tests/contract
  tests/temporal` suite passes (10247 passed), including Temporal replay for all 4 workflows.
- `sow/regenerate.py`'s `SowRegenerate` workflow was a 5th instance of the same run-mirror-then-
  notify duplication the entry above fixed, missed in that pass. It now calls `run_status.py`'s
  `mirror_run`/`notify_run` too (its docstring's workflow list updated to match). Found via a
  reconciliation-session code-quality survey of `sow/`. No behavior change — same activity, same
  fields, same retry policy and idempotency key as before; its own replay test
  (`tests/temporal/test_sow_regenerate.py`) still passes (3 tests).
- Deduplicated the `_gone`/`_load`/`_transition`/`_dispatch` helpers shared by the three
  `DocumentVersion` ingest stages (`scan.py`, `parsing.py`, `type_detection.py`): byte-for-byte
  identical (or, for `type_detection.py`'s inline transition, functionally identical) logic for
  raising a non-retryable "not found" error, loading a version with `session.expire_all()`, applying
  a state transition, and dispatching pending notifications after commit. Extracted into
  `server/workers/sbam_workers/ingest/stage_support.py`; `ocr.py` and the `DocumentIngestion`
  workflow's `non_retryable_error_types` list updated to the new location. `master_documents.py`
  keeps its own `_gone`/`_load` (a different model, `MasterDocument`, with established cross-imports
  into `master_ocr.py` and its tests) — left untouched rather than forced into the same abstraction.
  No behavior change; 302 relevant tests (including a full Temporal replay) pass.
- `sow/context.py`'s `build_context` divided by `len(chunks)` to get `mean_len` unconditionally; a
  bundle with zero usable chunks (every document unreadable or empty) whose masters/entities/hint
  alone still exceed `budget_tokens` reaches the `RANKED` branch with `chunks == []`, raising
  `ZeroDivisionError` instead of producing a context with empty chunk blocks (which the rest of the
  function already handles gracefully). Guarded with a `1.0` placeholder — `mean_len`'s value is
  never actually read when `chunks` is empty, since `_pick`'s own per-chunk loop has nothing to
  iterate. New regression test
  (`test_e6_2_context_ranked_with_zero_usable_chunks_does_not_crash`) reproduces the crash on the
  old code and passes on the fix. Also removed `sow/approve.py`'s `_tenant`, a dead function with no
  caller anywhere in the repo. Found via the same `sow/` module survey as the `SowRegenerate` entry
  above.
- Removed `certify/reuse_step.py`'s `BUNDLE_KEY_MISSING`, a reason-code constant never assigned
  anywhere (its siblings `NO_SOURCE`/`NOT_CERTIFYING`/`MANIFEST_INVALID` are all live; this one
  wasn't, with no comment marking it as planned-but-unwired). Fixed `build/ui_compile.py`'s output
  path guard: `(root / name).resolve()` already follows any symlink to its real target, so the
  `or path.is_symlink()` check right after it was always `False` and never caught anything;
  `root not in path.parents` is what actually keeps a file from escaping the job's own output
  (unchanged, still covered by `test_ui_build_t05_an_output_that_is_unsafe_or_incomplete_is_refused`).
  Found via a `build/`+`certify/` module survey (mandate 6: a Haiku subagent's read, personally
  re-verified before acting — e.g. its flagged `review_code_stage_activity` in `wiring.py` was left
  alone: its own docstring says "Not called by `SubSkillBuild` yet", a documented half-built
  foundation, not dead code). No behavior change; 63 relevant tests pass.
- `isatvon/regenerate_workflow.py`'s `IsatvonRegenerate` workflow was a 6th instance of the
  run-mirror-then-notify duplication already deduplicated for 5 other workflows (most recently
  `SowRegenerate`) — missed in that earlier pass, found via an `isatvon/` module survey. Now calls
  `run_status.py`'s `mirror_run`/`notify_run` like the other 5; `run_status.py`'s docstring updated
  to list it. No behavior change (same activity names, same field construction, same retry policy,
  same idempotency key); both replay tests pass, full `tests/temporal/` suite unaffected (433 passed,
  21 expected skips).
- Fixed a real crash in `isatvon/regenerate.py`'s `_store`: regenerating a whole Macro Skill (not one
  Sub-Skill) that previously had its extraction fail with zero Sub-Skill rows raised `IndexError` on
  `rows[-1]` the moment the model produced any Sub-Skill, because the "continue after the last
  existing row's order" formula assumed there was a last existing row. The API guard
  (the API's `regenerate.py`'s `_check`) does not refuse regenerating an empty macro — `any(... for s in
  subs.of_macro(macro_id))` is vacuously `False` when there are no rows — and
  `sub_skills.py`'s own docstring documents that a failed pass 2 "leaves the Macro Skill with no
  Sub-Skill", so this was reachable from a real FDE action (retrying a macro whose extraction failed
  outright), not a theoretical edge case. Fixed by defaulting the "last order" to `0` when there are
  no existing rows, matching `lowest_order`'s own established "0 when there is none" convention in
  the same function. New regression test
  (`test_e8_4_t11_regenerating_a_macro_with_no_sub_skills_does_not_crash`) reproduces the crash on the
  old code (confirmed by temporarily reverting the fix and re-running it) and passes on the fix; 17
  relevant tests pass, no order-numbering change for the existing (non-empty) case. Found via the
  same `isatvon/` module survey as the `IsatvonRegenerate` dedup (#1529) — kept as its own PR since it
  changes behavior, unlike that pure refactor.

### Security
- A deployed API (`SBAM_ENV` not development/test/ci) refuses to start when `TUSD_PUBLIC_URL`, the address browsers
  upload to, points at this machine (`localhost`, any `127.x`, `::1`, `0.0.0.0`, `*.localhost`). That is the
  misconfiguration behind DIG-5. Local development keeps the localhost default; `compose.deploy.yaml` already sets
  the portal's `/files/`.
- Replaced the vulnerable transitive `orjson` package with Trail of Bits' patched, API-compatible
  `meteorjson` shim and removed the resolved `filelock` exception from the dependency audit allowlist.
  Plan to migrate off the temporary fork before its maintenance window ends on 2027-05-31.

### Deploy
- Deploy secrets are readable by the non-root services again. Compose ignores per-secret `uid`/`gid`/`mode` outside Swarm, so the deploy
  overlay's per-secret ownership never applied (a rehearsal saw `api-migrate` fail). Secret files are now `root:<secrets group> 0440`
  (`SBAM_SECRETS_GID`, default 10100) and every service that mounts secrets gets that group through `group_add`; `scripts/check-secrets.sh`
  and compose-lint rule R8 enforce it. The Postgres container is the exception that a real isolated deployment exposed: the image drops to
  uid 70 with gosu, which resets supplementary groups, so `compose/postgres/prepare-tls.sh` (as root) copies the TLS key and cert to a
  postgres-owned tmpfs before the drop. `gen-tls.sh` now writes the TLS files as `root:<secrets group> 0440`. Existing VMs must `chgrp`/`chmod`
  their secret files once: `docs/runbooks/deploy.md`. Not verified here: a full release (only postgres, db-roles and api-migrate ran).

### Tests
- `client/e2e/stack/e00-upload-smoke.spec.ts` (DIG-45 follow-up): the first real-stack acceptance check. One small
  upload goes the way a browser sends it. It fails, naming the cause, when the API hands out this machine's address or
  when `/files/` answers with an HTML page instead of the file service. It passes only when the stored file comes
  back byte for byte.
- `sandbox-runner integration (e13_2)` is green again (#1494). The fixtures predated the tenant/project lineage foreign keys that
  PR #1488 added (a project for a tenant with no `tenants` row, code attempts with random sub-skill/workflow/dataset ids), so 44 of 64
  tests failed in setup. Test-only change: `a_sow` creates its tenant and the sandbox-run fixtures build real lineage. The temporary
  `workflow_manifests` row that stood in for the schema defect in #1497 is removed again (see Database).
- #1499's two follow-ups from #1494/#1498: the race in `test_e13_2_sandbox_runs_db.py` now connects as the runtime role
  `sbam_app` (`CONNECTION LIMIT` 140) with all 16 claimers at once, instead of the owner role `sbam` (capped at 5, four at a
  time) — a `runtime_sessions` fixture asserts the role and its table privilege before the race runs, so it fails loudly
  instead of quietly passing as the wrong role. The remaining missing-tenant fixture defect (`fk_projects_tenant_id_tenants`)
  is fixed in `test_code_attempts_db.py` and `test_code_bundles_db.py` (new `lineage_seed.py`/`tenant_seed.py` helpers, shared
  with the sandbox-runs fixtures); `test_e14_1_certify_db.py` and `test_e13_6_e14_1_cubesandbox.py` needed no change, since
  both already build their lineage through `certify_seed.py`'s `_approved_sow`/`seed_build`, already fixed. `compose-smoke`'s
  `make test-int` step is the CI job that runs this whole `@pytest.mark.integration` suite (none of these files are excluded).

### Engineering metadata
- Mandatory, removable engineering metadata layer. `docs/engineering/manifest.json` (schema `manifest.schema.json`) inventories the
  decision, handoff, ledger, ownership, changelog, plan and agent-rule records; `scripts/ci/engineering_metadata.py` checks it
  (`make metadata-check`, also run by `make standards`, pre-commit and the CI lint job), and a PR that changes `server/`, `compose/` or
  `client/src/` must change this file or carry the skip marker (`docs/engineering/README.md`). `make metadata-verify-removable` proves the
  removable records can be stripped (`strip --apply`) without touching the product. Rules: `docs/engineering/README.md`.

### Authentication and authorization
- DIG-8 (#1540): a member of two tenants is asked which organisation to work in. The deployed `browser-mfa` flow
  and the local realm keep Keycloak's Organization Identity-First step (username page, password page, second factor
  for every client). Neither portal asks for `organization`: the workspace picker is the only tenant picker, so a member
  of two tenants chooses once. Re-run `harden_realm.py` on a deployed realm.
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
- Context > Verify (#1487): `POST|GET /projects/{p}/knowledge/{kv_id}/verify`. The worker asks the LLM (`sbam-verify`,
  prompt `verify-knowledge`) for up to five question/answer pairs written from the newest readable knowledge graph and
  stores them on the version (migration 0108, `knowledge_versions.verification`); the screen shows them as a chat.
- #1544: `POST /projects/{id}/pipeline/start` (and the knowledge rebuild and SOW regenerate starts) no longer answer 409 "Another change
  to this resource is in progress" after the run has begun. `ProjectRepository.get_for_update` takes the project row `FOR NO KEY UPDATE`,
  not `FOR UPDATE`: since the lineage foreign keys (0090) the `temporal_runs` INSERT on the request's session needs `FOR KEY SHARE` on that
  row, which the route's own `FOR UPDATE` blocked until `lock_timeout`. A retry out of `KNOWLEDGE_FAILED` left the project `KNOWLEDGE_FAILED`
  (the run then failed with `INVALID_TRANSITION`). A second start and an archive still wait for the lock.
- Audit P1-4: no blocking database or file call runs on the event loop in an `async def` route any more. Held-patch accept/reject
  (`builds/router.py`), the repo-answer pending-question read, the SOW approval relay/redelivery reads and the storage readiness probe now
  run in worker threads; the request-scoped sessions of the Temporal-calling routes are closed in a thread too (`core/offload.py`).
  The staging proxy keeps one HTTP client per app (closed at shutdown, no cookie jar) instead of one per request.
  `tests/api/test_p1_4_*.py` stub the blocking step with a 0.3 s sleep and require `/health/live` to answer within 0.15 s.
  Verified on SQLite fakes only; not yet run against PostgreSQL or the pg security gate.
- `core/health.py`'s `keycloak_jwks` readiness check and `preflight/checks.py`'s two provider probes
  each built a new `httpx.AsyncClient` on every call (the readiness check runs every few seconds; the
  preflight probes run on every cache miss). New `core/shared_http.py` generalizes the staging
  proxy's per-app shared client above into a small reusable helper (one client per `app.state`
  attribute and event loop), and both call sites now use it, closed at shutdown by
  `core.lifecycle.close_app_resources` the same way. `identity/keycloak_admin.py`'s per-call admin
  client was left alone: it already carries a deliberate "ponytail" comment deferring that fix until
  the (rare) admin path is actually hot, and its headers carry a per-call bearer token, a different
  shape than a plain shared client. No behavior change; 84 relevant tests pass (new
  `tests/unit/test_core_shared_http.py` covers the helper directly).
- `accounting/expenses.py`, `accounting/repository.py` (plus `accounting/ledger/repository.py`, which
  imported the latter's private `_scope`) and `financial_reservations/exposure.py` each stringified the
  same 5-field `Attribution` tuple (tenant/project/user/run/attempt) into the same
  `list[str | None]` shape for their own canonical/fingerprint payload, all operating on the one
  `Attribution` type `metering/identity.py` defines. New `attribution_scope()` in that module is the
  one implementation now; the other four call sites (and `metering/identity.py`'s own
  `canonical_payload`) delegate to it. No behavior change; 260 relevant tests pass (the PostgreSQL-only
  tests in these modules were skipped, no owned scratch database in this environment).
- `accounting/repository.py`, `accounting/ledger/repository.py`, `metering/repository.py` and
  `consumer_inbox/repository.py` each sniffed `session.get_bind().dialect.name` and picked between
  `pg_insert`/`sqlite_insert` the same way, each raising its own module's error on an unsupported
  dialect. New `db/dialect_insert.py`'s `dialect_insert()` is the one lookup now; each call site keeps
  its own exception type/message. No behavior change; 226 relevant tests pass (PostgreSQL-only tests
  skipped, no owned scratch database in this environment).
- `llm/repository.py`'s `LlmCallRepository` wrote the same `tenant_id`/`project_id`/`deleted_at`
  predicate out in 7 methods (`of_build`, `spent_for_workflow`, `tokens`, `tokens_for_workflow`,
  `has_workflow`, `last_workflow`, `heaviest_build`) — unlike `spent`/`usage_by_alias`, which
  deliberately treat `project_id` as optional (a tenant-wide fallback when the context names no
  project) and were left exactly as they are. New `_in_scope()` is the one implementation of the
  7 methods' always-a-project predicate now; it is a distinct helper from the optional-project ones
  specifically so the two scoping rules can never be accidentally merged. No behavior change: 474
  relevant tests pass (budget-hardening, token-budget, build-timeline and the broader `llm`/
  `token_budget` suites; PostgreSQL-only tests skipped, no owned scratch database in this
  environment). Found via a `llm`/`llm_admission`/`llm_slots`/`token_budget` module survey (mandate
  6: a Haiku subagent's read over 18 files, personally re-verified before acting — traced every one
  of the 9 candidate occurrences field-by-field to confirm which genuinely shared the same predicate
  before merging any of them, since `LlmCallRepository`'s own base `_scoped()` helper has different
  optional-project semantics that would have been wrong to reuse here).
  Two further findings from the same survey, both outside the 18 surveyed files (in
  `server/workers/sbam_workers/llm/`, the worker-side Bifrost client — not touched this round,
  central/high-blast-radius code deserving its own dedicated review): a documented, deliberate gap
  (`budget.py`'s own "ponytail" comment: a call that outlives `llm_inflight_lease_seconds` stops
  being counted as reserved, lease renewal deferred) and an unconfirmed one worth checking next (in
  `client.py`'s `finally` block, a `store.add` failure after a real billed provider call would still
  release that call's budget reservation without ever having recorded its cost, undercounting spend
  — narrow, needs the actual config values and a careful read of the retry path before any fix).

- `request_change/service.py`'s `_store` (the POST that adds a change note) read the Workflow with a
  plain `get` before checking `notes.count(...) >= MAX_NOTES_PER_VERSION`, then inserted the note in
  the same transaction. Two concurrent POSTs (different `Idempotency-Key`s) could both read the same
  pre-insert count and both pass the limit check, storing more than `MAX_NOTES_PER_VERSION` notes for
  one Workflow version. `_targets` now takes a `for_update` flag, `False` for the read-only
  `list_notes` path (unchanged: no lock held for the length of a list request) and `True` for `_store`
  (the Workflow row is now locked with `get_for_update`, the same pattern `versioning/patch_generate.py`
  already uses for its own check-then-transition sequence), so a second concurrent POST now waits for
  the first to commit and sees its row count, instead of racing it. New regression test confirms the
  pre-fix code actually raced (reproduced against the unfixed `get` call before applying the fix) and
  that listing notes still takes no lock. No other behavior change: 29 relevant tests pass. Found via
  a `projects`/`versioning`/`request_change` module survey (mandate 6: a Haiku subagent's read over 22
  files, personally re-verified before acting — traced every caller of `_targets`, confirmed
  `WorkflowRepository` already has `get_for_update` via `StatefulRepository`, and confirmed the lock
  is scoped to the write path only, not the list endpoint).
- `workflow_commit/checks.py`'s `Evaluation.ui_record` field was always written (every `evaluate()`
  call passes the computed `WorkflowUiRecord` into it) but never read anywhere in the repo — the
  local `record` variable it carried is already used directly inside `evaluate()` itself for the
  manifest merge and digest checks, so propagating it out to callers was dead from the start.
  Removed the field and its positional argument. No behavior change: 47 relevant tests pass
  (`test_wg18_commit_api.py`/`test_wg18_commit_workflow.py`/`test_authentication_commit.py`), 362
  pass across the broader commit/registry/workflows suites. Found via a `workflows`/
  `workflow_commit`/`workflow_registry` module survey (mandate 6: a Haiku subagent's read over 18
  files, personally re-verified before acting — confirmed both that `record` is a real, actively-used
  value inside `evaluate()` (not itself dead) and that `ui_record` specifically has zero readers
  anywhere via a repo-wide grep, before removing only the unread field).
  Two other findings from the same survey, real but needing more care than a code-quality pass
  alone, left undone and documented here for a future round: a registry entry that fails to disable
  on a Bifrost 503 stays enabled indefinitely, since its only recapture path (`reconcile`) has no
  production caller (unconfirmed whether anything currently depends on that entry being disabled);
  and a Commit's status can read `COMMITTING` indefinitely after the Temporal orchestrator call that
  should follow a `REQUESTED` row actually fails, with no automatic re-check.
- `masters/scans.py`'s `_live` found a scan's accepted row by scanning its audit history
  (oldest first, per `entity_history`) for the FIRST row with `action == ACCEPTED`, not the newest.
  An `Idempotency-Key` abandoned for one upload (Temporal down) and then reused for a different
  file left that older, abandoned file's row before the new one, so a retry of the current live
  file was compared against the stale file's hash and wrongly rejected as
  `IDEMPOTENCY_KEY_REUSED` (422) instead of being answered as the idempotent replay it actually
  was. `status()` in the same file had already hit this and worked around it correctly, by
  searching `reversed(rows)` for the newest outcome; `_live` now does the same for the newest
  accepted row. New regression test reproduces the exact abandon-then-switch-then-retry sequence
  and was confirmed to fail on the pre-fix code (a 422 where a 202 replay was expected) before the
  fix was applied. No other behavior change: 28 tests pass in the scan suite, 229 across the
  broader `masters`/`n02b` test set. Found via a `masters` module survey (mandate 6: a Haiku
  subagent's read over 23 files, personally re-verified before acting — traced `entity_history`'s
  own ordering guarantee and the exact abandon/reuse/retry sequence that triggers the mismatch).
  A second, lower-confidence finding from the same survey — several routes can set a Rule's
  lifecycle status (approved/retired) through the generic master-entry create/version/import paths
  without going through `rules_service`'s approve/reject checks — is a product decision on scope,
  not a code bug, and is left for the owners rather than acted on unilaterally.
- `connections` (ADR 0030): `ConnectionTestConfig.url`, the test-connection probe target, was
  screened for scheme/credentials/control-characters but not for a pasted secret value, unlike the
  module's own `purpose`/`where_to_get` fields, which already refuse one via the same `SECRET_VALUE`
  pattern. The module's whole design is that no response model holds a value
  (`connections.py`'s own module docstring, enforced by a contract test that walks every response
  schema for a `value`/`secret`/`ciphertext` property) — but an FDE pasting a live key into a test
  URL's query string (`?api_key=sk-...`) would have it stored in plaintext and returned by every
  `GET` on that connection, since `test_config.url` passes straight through `view()` with no such
  property name to trip the schema walk. `_https_without_credentials` now also runs the existing
  `SECRET_VALUE` check on the URL. New test cases added to the existing parametrized URL-rejection
  test, confirmed to fail on the pre-fix code (via `git stash`) before the fix was applied. 380
  tests pass across the connections/wg16 suite; `make contracts` regenerates with no schema change
  (this is a runtime validation rule, not a shape change), so no client-side drift. Found via a
  `connections` module survey (mandate 6: a Haiku subagent's read over 16 files, personally
  re-verified before acting, with extra scrutiny given the module's secret-handling stakes).
  Two further findings from the same survey, real but not fixed this round: a non-Latin-1
  character in a stored key can raise an uncaught `UnicodeEncodeError` during a test-connection
  probe instead of the intended 422 (needs tracing how far the resulting exception text travels
  before a fix is safe); and the test-connection gate can mark a target `TESTED` using a stale
  probe result if the FDE edits `test_config` mid-probe (`record_test` only version-checks the
  stored value, not the test config itself) — both documented here for a future round. This touches
  `server/contracts` (hot file, D3-owned per `.claude/rules/shared-files.md`): the diff is one
  validator line plus its test case, flagged here for that owner's review.

### Workspace
- Admin Activity (DIG-41, #1542) shows the tenant's server audit log (`GET /admin/audit`): who, what changed and
  when, one row per changed field, Load older for the next page. It replaces the browser-only log.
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
