# State Machine Inventory, Audit & Validation

> Status: **IN PROGRESS** (Brain-led audit, 2026-11-27). Inventory first; no refactors until findings
> are reviewed and prioritized. Evidence lines cite `file:line` at `dev@6737403d`.
>
> Scope: ALL explicit and implicit state machines across backend (API + Temporal workers), database,
> contracts, and frontend. Sources: `server/contracts/sbam_contracts/state_machines.py`,
> `server/api/sbam_api/state_machine/`, `docs/design/14-state-machines.md` (intended spec).

## How state is governed (the authoritative path)

- **Definition (single source):** `server/contracts/sbam_contracts/state_machines.py` — 7 machines as
  immutable transition tables `(from_state, event, to_state, actor)`. Import-time `_check_definition`
  rejects unknown states, duplicate `(from,event)`, terminal-with-outgoing-edge, and edit-on-locked.
- **Authoritative check:** `can_transition(machine, from_state, event, actor)` — the ONLY decider.
  Called from exactly one place: `state_machine/service.py:186` (confirmed by grep B1.3).
- **Enforcement service:** `state_machine/service.py` — `apply_transition` / `apply_create` / `transition`.
  Per transition: `SELECT … FOR UPDATE` (404 if missing/other tenant) → idempotency replay →
  `expected_row_version` stale → **412** → `can_transition` (409 INVALID_TRANSITION, **423** LOCKED,
  forbidden actor → security audit on a *separate* connection) → state change + `row_version+1`
  (frozen row refused by DB trigger → **423**) → one `audit_log` row + one `notification_outbox` row.
  All in the caller's txn; rolls back together.
- **DB guard:** every `Stateful` model emits `state_check(MachineName.X)` → `CHECK (state IN (...))`
  built from the machine's enum (`state_machine/stateful.py:25`), plus a frozen-row UPDATE trigger.
- **UI:** reads `schemas/state_machines.json` (exported by `make contracts`, drift-checked) read-only;
  never decides transitions (TD §14.8).
- **Actors:** FDE, ADMIN, SYSTEM. API handlers pass the caller; Temporal activities pass SYSTEM with
  idempotency key `"<run id>:<step>"` so a retry is a no-op.

**Design-vs-code parity:** the 7 tables in `state_machines.py` match `docs/design/14-state-machines.md`
§14.7/§14.8 **row-for-row** (verified 2026-11-27). Intended == implemented at the definition level.

---

## A. Explicit state machines (the 7)

Each is bound to one SQLAlchemy `Stateful` model (B1.1) and registered for the pipeline activity
(`register_entity`, B1.3).

| # | Machine | Entity model | Table | Initial | Terminal | Locked |
|---|---|---|---|---|---|---|
| 1 | `project_pipeline` | `projects/models.py:19 Project` | `projects.state` | IDLE | CANCELLED | — |
| 2 | `workflow` | `workflows/models.py:24 Workflow` | `workflows.state` | CREATED | CANCELLED | CERTIFIED, FROZEN |
| 3 | `document_version` | `ingest/models.py:54 DocumentVersion` | `document_versions.state` | UPLOADED | PURGED | — |
| 4 | `sow_version` | `sow/models.py:65 SowVersion` | `sow_versions.state` | GENERATED / GENERATION_FAILED / IN_REVIEW | SUPERSEDED | APPROVED, SUPERSEDED |
| 5 | `sub_skill` | `isatvon/models.py:53 SubSkill` | `sub_skills.state` | DRAFT / CERTIFIED / INVALIDATED | SUPERSEDED | CERTIFIED, FROZEN, SUPERSEDED |
| 6 | `agent` (Macro Skill) | `isatvon/models.py:28 MacroSkill` | `macro_skills.state` | PENDING | — (none) | CERTIFIED, FROZEN |
| 7 | `knowledge_version` | `knowledge/models.py:25 KnowledgeVersion` | `knowledge_versions.state` | BUILDING | FAILED, OUTDATED | READY, OUTDATED |

Full state lists, transition matrices, triggers, guards and actors are the tables in
`state_machines.py` and mirrored in `docs/design/14-state-machines.md` §14.7 (parity verified). They
are not duplicated here to keep one source of truth; this audit records ownership, consistency and
findings per machine below.

### Ownership & source of truth (explicit machines)
- **Source of truth = the `state` column**, mutated only through `state_machine/service.py`. No code
  path writes `.state =` directly (B1.6: none found in the worker sweep; `can_transition` single-call
  at service.py:186). API responses expose it (`projects` exposes `state` as `pipeline_state`).
- **Who triggers:** API handlers (FDE/ADMIN) and Temporal activities (SYSTEM via `pipeline_state.py`
  and per-module create/transition calls — call sites enumerated in B1.2).
- **Temporal mapping** (`pipeline/project_pipeline.py`): failure events routed by machine —
  `ingestion_failed`/`knowledge_failed`/`sow_generation_failed` → PROJECT_PIPELINE;
  `extraction_failed`/`schema_failed`/`workflow_validation_failed` → WORKFLOW (B1.3).
  Workflow created by `sow_approved` (create=True) at `project_pipeline.py:363`.

### Per-machine notes
- **project_pipeline:** `WORKFLOW_CREATED` re-enters `INGESTING` (`start_processing`) or `SOW_REVIEW`
  (`start_scope_change`) for scope change — a legal re-open by design, not an illegal terminal re-open
  (terminal is only CANCELLED).
- **workflow:** `schema_failed` BUILDING→ISATVON_REVIEW (#694) lets a failed `schema.sql` return to the
  workbench; corresponding Sub-Skill `build_aborted` BUILDING→VALID.
- **document_version:** two paths to REJECTED (malware, type_rejected). `PARSE_FAILED retry` returns to
  SCANNING (re-runs the whole DocumentIngestion). `DELETED restore` → UPLOADED (re-scan+parse, 90-day).
- **sow_version:** three creation events; `APPROVED` locked; new approved version → prior `SUPERSEDED`.
- **sub_skill:** the richest machine (14 states). Multiple failure classes map to distinct states
  (DEPENDENCY_FAILED, BUILD_ERROR, TESTING_BLOCKED, NEEDS_FDE_REVIEW). `BUILD_ERROR retry` is ADMIN
  (platform defect) while `recover` is FDE (#925). `isatvon_review_required` guards self-certification
  after a meaning-changing correction (#446).
- **agent:** the only machine with **no terminal state** (FROZEN loops back via `start_patch_version`).
  Audit note: terminal=frozenset() is intentional (freeze is not terminal; a patch re-opens BUILDING).
- **knowledge_version:** READY is locked and also non-terminal (can be SUPERSEDED→OUTDATED).

---

## B. Implicit state machines (status/flag fields NOT governed by the 7)

> These carry lifecycle meaning but are **not** routed through `can_transition` / the SM service.
> Enumeration in progress (Builder sheet B2). Confirmed so far:

### B-1. `Project.status` — ProjectStatus {ACTIVE → ARCHIVED}
- **Location:** `projects/models.py:46` `status: String(20) default ACTIVE`; enum
  `contracts/projects.py:92 ProjectStatus = {ACTIVE, ARCHIVED}`.
- **Transition:** `archive` sets `project.status = ARCHIVED` directly at `projects/service.py:212`.
  Guards reject operations on an archived project at `service.py:78` and `:202`.
- **Classification:** implicit, ungoverned.
- **FINDING (F-1, severity: medium):** archive is a **direct column write that bypasses the
  state-machine service** — no `row_version`/If-Match concurrency check and no `audit_log` row via the
  SM path. Separate from `pipeline_state`, so not a dual-source conflict, but an ungoverned lifecycle
  on a tenant entity. **To verify:** (a) is ARCHIVED reversible (un-archive)? (b) is the archive action
  audited by any other mechanism? (c) should it be a 2-row machine or stay a simple flag with its own
  audited service method?

### B-2. `master_entries.status` — `ck_master_entries_status_valid` (migration 0011)
- Implicit; hand-written CHECK constraint (B1.5). Enumeration of states/transitions pending.

### B-3. `temporal_runs.state` — `ck_temporal_runs_state_valid` (migration 0002)
- The Temporal run mirror. Implicit; hand-written CHECK. States/transitions pending.

### B-2b. `document_versions.scan_status` — ScanStatus {CLEAN, INFECTED, SCAN_FAILED}
- Second lifecycle column on the DOCUMENT_VERSION row. It is the scan **verdict**, orthogonal to the
  machine `state` (process stage). Written directly in `workers/ingest/scan.py:130/145/199`; the same
  activity also calls `apply_transition` (`scan.py:218`). Reset to None on re-scan (`retention.py:357`).
  Drives `is_downloadable` (`ingest/rules.py:39`) and access gating (`ingest/access.py:84`). See F-2.

### B-5. `SowVersionStatus` (sow_api) — API DTO mirror of `SowVersionState`
- Same five values; built as `SowVersionStatus(row.state)` (`sow/versions.py:89`, `sow/approve.py:112`).
  Not a second source of truth; a hand-maintained duplicate enum — drift risk, see F-3.

### B-6. Auth/identity lifecycles (security-relevant)
- `tenants.status` {ACTIVE, SUSPENDED} (`ck_tenants_status_valid`, 0005).
- `users.status` {INVITED, ACTIVE, ...} (`ck_users_status_valid`, 0008). INVITED→ACTIVE is a
  compare-and-set outside the SM (`identity/service.py:542`), but the change IS audited (`:358`).
- Per-user per-`sid` session revocation state (`identity/revocation.py`). Keycloak event-driven.
- **To assess:** these govern access; confirm suspension/revocation are enforced on every request and
  audited. Candidate for its own small machine or documented guarded transitions.

### B-7. Build/test sub-lifecycles (under the pipeline, not the SM service)
- `upload_reservations.status` (ReservationStatus, 0007); `code_attempts.status` (CodeAttemptStatus,
  no default, 0017/0022; `attempt` counter 0..2, `builds/models.py:46`); `gate_results.status` (0033);
  `sandbox_runs.status` {STARTED, FINISHED} (0049); `test_runs.state` (TestRunState, 0042);
  `workflow_schemas.status` (0036); `llm_calls.status` (0015); `registered_workflows.status` (0056);
  `knowledge_sources.status` {ADDED, FAILED} (0016); `master_entries.status`,
  `master_documents.scan_status`/`parse_status` (0011/0021); `temporal_runs.state` (RunState, 0002 —
  mirror of Temporal executions, likely intentionally outside the 7).
- All enforced by DB CHECK; none routed through `apply_transition`. **To assess per field:** is each
  write compare-and-set / idempotent / audited, and are illegal transitions possible?

### B-8. Contract enums not yet traced to a table/owner
- StagingState, CommitState, StagingStartStatus, MastersScanState, ConnectionStatus, ChangeNoteStatus,
  ManifestStatus, CertificationState, LibraryStatus, AttachStatus, ChooseRepoStatus, PipelineStage,
  BuildStage, CoverageStatus, ParseStatus, SourceStatus, PipelineStepStatus. To trace in a later pass.

### B-9. Frontend request states (loading/success/error/retry/empty/forbidden)
- Not yet enumerated. The UI reads `schemas/state_machines.json` read-only (TD §14.8); per-screen
  request lifecycles are a separate implicit layer to audit for the required UI states.

---

## C. Findings log (severity-ordered; to be prioritized with the user)

| ID | Severity | Area | Finding | Status |
|---|---|---|---|---|
| F-1 | Medium | projects | `Project.status` archive bypasses SM service (no row_version, no SM audit row) | OPEN - verified by grep (projects/service.py:212), fix not scoped |
| F-2 | Low | ingestion | `document_versions.scan_status` written outside SM service; verify same-txn with the `state` transition | OPEN - not yet verified |
| F-3 | Low | sow | `SowVersionStatus` duplicate enum can drift from `SowVersionState`; add equality guard test | OPEN - not yet verified |
| F-4 | Info | analytics | 3 of 7 machines emit no analytics events (knowledge/document/agent) | OPEN — confirm intent; not yet verified |

(More to come as implicit enumeration and consistency checks complete.)

---

## D. Coverage, inaccessible & uncertain areas (explicit per audit rules)

- **Test baseline (2026-11-27, GREEN):** import-time `_check_definition` passes for all 7 machines
  (X1, exit 0). `pytest tests/unit -k "state_machine or transition"` = **322 passed, 0 failed**, 29.5s
  (X2). State-check drift covered by `tests/unit/test_e0_15_state_check_drift.py`,
  `tests/integration/test_state_check_constraints_db.py`, helper `tests/state_checks.py` (B1.5).
  The explicit layer is well-tested; the implicit machines (B-1..B-9) need their own transition tests.
- **Not yet traced:** frontend state rendering vs. `state_machines.json`; Temporal replay-determinism
  of transition calls; concurrency behavior under real DB (integration, needs `make up`).
- **Grep limits:** B1.5 did not match generated CHECKs for documents/sow/knowledge/workflows/sub_skills
  (they go through the `state_check` helper, not a literal `CheckConstraint`); confirmed indirectly by
  the drift tests. A direct `.state =` assignment outside the service would not be caught by B1.6 greps
  — to be checked by a targeted scan.
