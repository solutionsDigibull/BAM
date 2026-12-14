# State-machine service caller trace

Scope: every production caller (tests excluded) of `apply_transition`, `apply_create` and the one-shot
`transition()` defined in `server/api/sbam_api/state_machine/service.py`. Evidence only — classification
(joined / restricted_identity / genuinely unmigrated / something else) is 62cbbc's call, not made here.

As of commit `97fd190a` on `integration/local-20261211`.

## Method

1. `grep -rn "apply_transition(\|apply_create("` across `server/` (API + workers), excluding `tests/`,
   excluding definition/import lines.
2. For each hit, traced the enclosing function, then grepped its callers repo-wide (never scoped to
   `sbam_api` only — see the correction below).
3. For every claim that a call runs inside `run_joined`, read the actual closure passed to `run_joined`
   — never inferred from a file being named `joined.py`.
4. For every worker claim, read the actual activity decoration and session/pool construction
   (`RoutedSessions` / `run_job_activity` / `run_fenced`), never inferred from the file living under
   `server/workers/`.
5. For every import, confirmed `from sbam_api.state_machine(.service) import apply_transition/apply_create`
   actually resolves to this module — see the false-positive below.

## Corrected count

Raw regex hits: 56, across 31 files. **Real call sites: 54.**

Two hits are a false positive: `invitations/service.py:142` and `invitations/joined.py:30`. That module
defines and calls its **own**, locally-scoped `apply_create(session, actor, body, config, ...)`
(`invitations/service.py:149`) — it has no top-level or local `from sbam_api.state_machine import
apply_create`, confirmed by grep. It is a same-named, unrelated function (invitation-row creation), not
a call into the state machine. Excluded from everything below.

`transition()` (the one-shot apply+commit+dispatch wrapper, `service.py:134`) has **zero production
callers** anywhere in the repo — confirmed by a repo-wide grep for the bare name, the only matches being
unrelated same-named methods (`workflow_commit/ports.py::StateMachineFreezer` does NOT define a method
called `transition` that calls this — it defines its own `transition` static method, which itself calls
`apply_transition` directly, see below; `finance_gateway.py`'s `executor.transition` is a different
Protocol method entirely).

## The one mechanism that governs every API-side call site

Every router with a `joined.py` counterpart follows the same idiom, confirmed by direct read in every
case listed below, not assumed from naming:

```python
runtime = runtime_for(request.app.state)
if runtime is not None:            # or "is None" with branches swapped — same semantics
    from sbam_api.<module> import joined
    return await joined.<x>_via_runtime(...)   # business/commit closure -> run_joined(...)
<module>.<direct service call>(...)            # "legacy"/"default" branch
```

`runtime_for()` (`core/joined_mode.py`) returns `app_state.joined_commands`, which `main.py` only sets
when `Settings.joined_commands == "required"`. The settings model validator
`_joined_commands_required_when_deployed` (`core/settings.py`) raises `SettingsError` at startup if
`joined_commands != "required"` **and** `deployed_env(sbam_env)` is true — there is no override. So the
"legacy"/direct branch in every one of these routers is **provably dead code in any deployed
environment**, confirmed by the actual validator, not by the comment next to the `if`. This single fact
disposes of the "legacy fallback" half of every dual-path router below; it is not re-argued per file.

## API-side call sites (confirmed via `run_joined`)

Each entry: function (file:line) → wrapper in `joined.py` → confirmed by reading the actual closure
passed to `run_joined`.

| Function | Wrapper | Router dual-path confirmed |
|---|---|---|
| `sow/new_version.py` (`_open`/`_commit`, via `move`) | `sow/joined.py` | `sow/router.py` |
| `sow/versions.py::save` | `sow/joined.py` | `sow/router.py` |
| `sow/approve.py::_prepare` | `versioning/joined.py` **and** `sow/joined.py` (two entry points, same function) | both routers |
| `sow/regenerate.py::_commit` | `request_change/joined.py`, `versioning/joined.py`, `sow/joined.py`, `isatvon/joined.py` (four entry points) | all four routers |
| `request_change/new_version.py` (`_open`/`_commit`, via `move`) | `request_change/joined.py::new_version_via_runtime` (`commit` closure → `run_joined`, confirmed `request_change/joined.py:140-175`) | `request_change/router.py:70-100`, same idiom, branch order inverted (`if runtime is not None:` first) but identical semantics |
| `ingest/retention.py` (`delete_document`, `restore_document`, `retry_document`, `undo_retry_document`) | `ingest/joined.py` (`*_via_runtime`, each builds a `business` closure, confirmed lines 1-160) | `ingest/router.py`, 6 confirmed `runtime_for` occurrences |
| `isatvon/edits.py::_store_content`'s nested `move` (the file 62cbbc already verified) | `isatvon/joined.py::edit_sub_skill_via_runtime` → `_run` helper (line 28) → `run_joined` | `isatvon/router.py:142-166` — re-confirmed independently here, same mechanism |
| `isatvon/generate.py::_enter_building` | `isatvon/joined.py::generate_via_runtime` → shared `_signal_command` template (line 126) → `run_joined` (confirmed at the template's tail) | `isatvon/router.py:305-331` |
| `isatvon/rebuild.py::_retry` | `isatvon/joined.py::rebuild_via_runtime` → same `_signal_command` template | same router |
| `isatvon/joined.py::compensate` (signal-withdrawn compensation, inside `_signal_command`, line 219) | itself wrapped in a second, nested `run_joined` call (line 229) | n/a — compensation path, not router-reached |
| `pipeline/service.py::_commit_start` | `pipeline/joined.py` (`business` closure, line ~78) → `run_joined(command="pipeline_start")` | `pipeline/router.py:58-62` |
| `pipeline/joined.py::compensate_start`'s own `apply_transition` (line 128, its own call, separate from `_commit_start`) | same file, `business` closure → `run_joined(command="pipeline_start_compensate"...)` | n/a — compensation path |
| `projects/service.py::create`'s `apply_create` counterpart | `projects/joined.py::create_via_runtime` (reimplements the write inline — does **not** call `service.create`, confirmed; same `apply_create` call, different code path) | `projects/router.py:63-78` |
| `invitations/service.py::create` / `apply_create` (invitations' own, unrelated function) | n/a | n/a — **excluded, false positive, see above** |

## API-side files reached ONLY from a worker, despite living under `api/sbam_api/`

Confirmed by widening the caller grep to the whole `server/` tree after an initial `sbam_api`-only grep
wrongly suggested dead code (see Errors/corrections). Four cases:

1. **`knowledge/service.py::finish_version`** (nested `move` closure, line ~167) — callers:
   `server/workers/sbam_workers/knowledge/build.py:347`, `server/workers/sbam_workers/knowledge/bundle.py:160`.
   No API/`joined.py` caller at all. Needs the worker-side (restricted-LOGIN) confirmation, not the
   API-side one — not yet independently re-verified for this specific pair beyond confirming the two
   call sites exist; flagged for the worker-side pass below.
2. **`ingest/service.py::post_finish`** (line 448) — called only from `ingest/router.py` (`_register`,
   `_post_finish`, lines 471/519/531), inside the **tusd upload webhook** handler. This is a third,
   distinct authorization boundary, neither `run_joined`/COMMAND nor a Temporal-activity worker: the
   handler's `_webhook_session()` helper (`ingest/router.py:476-491`) opens
   `sessions.for_tenant(tenant_id, PrincipalPurpose.JOB)` when `sessions` is a `RoutedSessions` — i.e. the
   **same restricted JOB principal workers use**, gated by a webhook-secret capability check
   (`service.precheck`/`service.finish_tenant`) instead of `run_joined`. This is the task's point (4):
   neither bucket, mechanically equivalent to the worker path but reached from an HTTP webhook.
3. **`versioning/freezer.py`** (`_system`, line 89; and the inherited `StateMachineFreezer.transition`
   static method at `workflow_commit/ports.py:192`, invoked as `self.transition(...)` at
   `versioning/freezer.py:130`) — both reached only via `OrderedFreezer.freeze()`
   (`versioning/freezer.py:104`), whose only caller anywhere is
   `server/workers/sbam_workers/commit/activities.py:116` (`self.freezer.freeze(...)`) and `:284`
   (`OrderedFreezer()` construction). Worker-only, despite the physical location. Worker-side routing
   for `commit/activities.py` not independently re-verified here — flagged for follow-up.
4. **`sow/service.py::record_generation`** (line 45) — only caller:
   `server/workers/sbam_workers/sow/generate.py:262`. Worker-only.

`workflow_commit/ports.py::StateMachineFreezer.transition` (line 192, a `@staticmethod`, **not** the
state-machine's own `transition()` one-shot function — a different, locally-defined method that happens
to share the name) is the only call to `apply_transition` in that file; it is reached exclusively through
case 3 above.

## Worker-side call sites

Confirmed via actual activity decoration and the actual session/pool construction, not via file location.

**The shared "Bar 2" worker mechanism** (same one independently verified in the rf05/rf06 and
finance-gateway tasks this session): `pipeline_state.py::apply_pipeline_transition`
(`@activity.defn(name="apply_pipeline_transition")`, line 106) is the clearest, most explicit instance:

```python
pool = sessions()
if isinstance(pool, RoutedSessions):      # Bar 2: real isinstance check against the real class
    outcome = _fenced(pool, req, model)   # -> run_job_activity(pool, JobRunRef(...), ...)
else:
    with pool() as session:
        outcome = _apply(session, req, model)   # unfenced, dev-only path
```

`_fenced` (line 127) wraps the same `_apply`/`apply_create`/`apply_transition` call in
`run_job_activity`, under the activity's own Temporal workflow id + run id, which the database re-judges
against the grant tree, tenant, project, lease and revocation at call time. A revoked/unregistered run
writes nothing (`JobRefusedError` → non-retryable `ApplicationError`).

The following single-hop activities were confirmed the same way: one real `@activity.defn`, one
production business function containing the `apply_transition`/`apply_create` call, no other caller:

| File | Business function | Activity |
|---|---|---|
| `ingest/attachments.py` | `_register` (line 135, call at 207) | `register_attachments` (`@activity.defn`, 345) |
| `workflows/create.py` | `_insert` (line 88, call at 106) | `create_workflow` (`@activity.defn`, 149) |
| `isatvon/regenerate.py` | calls at lines 160, 230, 240 | `regenerate_skills` (`@activity.defn`, 366) |
| `isatvon/macros.py` | `_store` (line 265, call at 286) | `extract_macro_skills` (`@activity.defn`, 409) |
| `isatvon/carry_over.py` | `carry_over` (line 143, calls at 62/74) | `carry_over_workflow` (`@activity.defn`, 179) |
| `isatvon/sub_skills.py` | `_store`/`_store_rework` (419/560, calls at 450/460), reached via `extract_for_macro` (643) → `_rework`/direct, traced hop-by-hop | `extract_sub_skills` (`@activity.defn`, 693) |
| `ingest/retention.py::purge_document` | (separate file; see API-side table, physically in `api/`) | called from `ingest/purge_activities.py:86`'s `@activity.defn(name="purge_document")` (line 74) — the worker activity delegates to the API-side function; the activity's own pool/session routing was confirmed to exist but the delegation's tenant-context handoff was not re-traced line-by-line here |

Not independently re-verified to the same depth in this pass (confirmed only that an `@activity.defn`
exists in the same file and a call chain reaches it; the Bar-2 `isinstance(pool, RoutedSessions)` /
`run_fenced`/`run_job_activity` branch itself was not re-read for each): `certify/workflow.py`
(`certify_macros`/`validate_workflow`/`certify_workflow`, calls at lines 473, 491),
`certify/reuse_step.py` (`reuse_certifications`, call at line 338).

## A confirmed gap: `mirror.py`'s sweep functions are not activities at all

`server/workers/sbam_workers/mirror.py` has 5 `apply_transition` call sites in this trace
(`_abandon`, `_abandon_rebuild`, `_abandon_regenerate`, `_abandon_new_version`, plus the compensation in
`start_orphan_isatvon_regenerates`'s neighborhood — grouped here as one cluster since they share the
identical pattern). None of their enclosing public functions (`start_orphans`, `start_orphan_rebuilds`,
`start_orphan_regenerates`, `start_orphan_isatvon_regenerates`) carry `@activity.defn` — only
`update_run_mirror` (line 106) does, elsewhere in the same file.

Confirmed mechanism for automatic tenant scoping: `server/workers/sbam_workers/tenant_scope.py`'s
`TenantScopeInterceptor` is a Temporal **activity** interceptor — it only runs for inputs passed through
Temporal's activity-execution path, and it auto-detects a single `tenant_id` on the activity's input to
call `worker_tenant_scope(tenant)` for the duration. Its own docstring: "Platform jobs (no tenant) must
iterate tenants explicitly and open one scope per tenant."

`_abandon` and its siblings are plain Python functions invoked directly inside a sweep loop over
multiple tenants' orphans (`for orphan in candidates: ... _abandon(orphan)`), **not** through Temporal's
activity path, so the interceptor never runs for them. They then call `with sessions()() as session:` —
a bare call with no `worker_tenant_scope` anywhere in the file (confirmed: `grep -n
worker_tenant_scope server/workers/sbam_workers/mirror.py` → no hits, vs. four other worker files that
do call it: `tenant_scope.py`, `sow/approval_relay.py`, and two API-side files).

If `WorkerSettings().db_routing == "on"` (the restricted/deployed mode — `sessions()` then returns a
`RoutedSessions` built by `build_sessions(settings)`), `RoutedSessions.__call__` resolves its tenant via
`_WORKER_TENANT.get()` (unset here) falling through to `current_route()` (a request-scoped contextvar,
also unset in a background sweep) — this fails closed (`PrincipalUnavailableError`), not an insecure
cross-tenant read. It is not a security hole. But it means **this whole sweep path has no working,
restricted-identity-covered database access under `db_routing=on`** — it is neither "joined" (it isn't
API/COMMAND) nor a correctly-scoped "restricted_identity" worker path (the scope call is missing), it
would simply raise on every DB access in that mode. Flagging as-is; not fixed here (read-only trace,
`db_routing`'s actual value in deployed environments not independently confirmed in this pass).

## Errors and corrections made during this trace (kept here, not polished away)

- An initial grep for `apply_transition(`/`apply_create(` scoped to `server/api/sbam_api` only found
  zero callers for `knowledge/service.py::finish_version`, wrongly suggesting dead code. Widening to the
  whole `server/` tree found the real callers in `server/workers/sbam_workers/knowledge/{build,bundle}.py`.
  Repeated for every subsequent "zero callers" result before treating any as real (none were).
- `isatvon/generate.py::_enter_building` initially showed zero callers because it's invoked as a bare
  function reference (`asyncio.to_thread(_enter_building, ...)`), which a literal `_enter_building(`
  grep does not match. Found by reading `start_generate`'s body directly.
- `invitations/service.py`/`invitations/joined.py`: see "Corrected count" above — a same-named, locally
  defined `apply_create` with no import from `state_machine`, caught only by checking the import line
  for every file in the list, not just the ones that looked unusual.

## Not yet traced to the same depth (handed back, not guessed at)

`certify/workflow.py` and `certify/reuse_step.py`'s own Bar-2 routing (see above); the exact
`db_routing` value in deployed environments for `mirror.py`'s sweep gap; `ingest/purge_activities.py`'s
delegation into `ingest/retention.py::purge_document`'s tenant-context handoff.

## Spot-check (ce6489, 2026-12-15)

9 claims independently re-verified by direct read against commit `33a9c0fa` (one commit ahead of this
doc's `97fd190a`, no contradictions): both API-side dual-path idioms, the inline-reimplementation claim
in `projects/joined.py`, both worker-only-despite-location cases, both security-relevant claims (the
mirror.py gap and the invitations false positive), and `transition()`'s zero-caller claim. One staleness
note, not an error: `6275e0ca` (ISA-2, landed between this doc and the spot-check) shifted line numbers
by 1-2 in `isatvon/macros.py`/`sub_skills.py`/`carry_over.py`/`regenerate.py` and added Bar-2
`fenced_rerun` wrapping to them — the doc's structural claims ("single real activity, no other caller")
still hold for all four files.

## Classification (62cbbc, 2026-12-15) — the three writers.json entries this file actually tracks

`writer_inventory.py` tracks exactly three writers for this module: `apply_create` (line 97),
`transition` (line 134, the one-shot wrapper), and `_record_denied` (line 237). `apply_transition`
itself is not an independently tracked writer (it writes via `repo.update()`, not a literal
`add`/`flush`/`commit` the tool scans for) — so the mirror.py gap above, real as it is, is not a
writers.json classification question; it's the bug fix already assigned to 2e934f.

- **`apply_create` → exempt.** Repository primitive, protected by every confirmed caller above: API
  callers all run inside `run_joined` (table "API-side call sites"), worker callers all run inside
  `run_job_activity`/`run_fenced` (Bar-2, table "Worker-side call sites"), and the one webhook caller
  (`ingest/service.py::post_finish`) runs under the restricted JOB principal via `_webhook_session`.
  No confirmed caller of `apply_create` specifically falls into the mirror.py gap (that gap is
  `apply_transition`-only, per the trace's own "A confirmed gap" section).
- **`_record_denied` → exempt.** Only reachable via `_allowed()`, itself only called from
  `apply_transition`/`apply_create`. Writes a security-event audit row on its own connection
  (durability for a denial even if the caller's transaction rolls back) using whatever principal the
  caller already established — it has no independent authority surface beyond what protects its callers.
- **`transition` → NOT classified exempt, flagging to the reviewer instead.** This one doesn't fit the
  "protected by its callers" pattern, because the trace found it has **no callers at all** — "protected
  by a caller" doesn't apply to a function nothing calls. Marking it exempt with the same reasoning as
  the other two would misdescribe why it's safe (it isn't "safe because X protects it"; it's inert
  because nothing reaches it) and could mask a real gap if someone adds a caller later without routing
  through `run_joined` first. This needs an owner decision, not a batch reclassification: is `transition()`
  intentional public API held for a future caller (in which case it should probably stay `unmigrated`,
  or get an explicit "exempt: unused, kept as public API, any future caller must itself be
  joined/restricted" note), or is it dead code from before the `run_joined`/direct-session split existed
  and safe to delete? Not deciding this myself; sent to 769755 alongside this write-up.

**Proposed writers.json delta** (2 of 3; `transition` held pending the above): `apply_create` and
`_record_denied`, `customer_command.unmigrated` 18 → 16, `customer_command.exempt` 18 → 20. Not
self-applied — same convention as the earlier customer_command delta.
