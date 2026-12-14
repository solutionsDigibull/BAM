# Writer-migration batch assignment (investigation snapshot)

**Status: investigation/inventory record, not a security decision.** The binding templates and the
category→status table live in `writer-migration-patterns.md` and `writer-migration-contract.md`;
this doc exists so the tester investigation reported over Imbo on 2026-12-15 is a findable,
versioned artifact for batch-assigning builders, instead of only living in chat history. Figures
below are a snapshot as of the commit named in each section — see §6 for what has already moved on
since.

Investigation run from `~/Arch - Work/BAM` (canonical checkout) on `integration/local-20261211`,
read-only: no code changed, nothing pushed, no DB touched.

## 1. Writer counts (as of commit `249f401e`)

Ran `server/.venv/bin/python scripts/writer_inventory.py --check`, then `git checkout --
docs/implementation/writers.json` immediately after (builders never hand-edit `writers.json`; the
owner applies deltas — writer-migration-patterns.md §9.4). Exit code was 1: one new, undeclared
writer (§2) — everything else in the regen diff was line-number drift from unrelated edits, no
reclassifications.

Discovered total: **174 unmigrated / 500 writers** (drift of +1/+1 from the previously-known
173/499). By category:

| Category | Total | Unmigrated |
|---|---|---|
| authority | 11 | 0 (8 exempt, 3 restricted_identity) |
| customer_command | 102 | 23 |
| derived_publication | 71 | 57 |
| financial | 15 | 7 |
| operator_tool | 9 | 0 (9 exempt) |
| platform_maintenance | 26 | 17 |
| primitive | 17 | 9 |
| privileged_admin | 84 | 6 (see §2 — was 5) |
| tenant_job | 165 | 55 |

## 2. New undeclared writer

`server/api/sbam_api/identity/recovery_reconcile.py::reconcile_recovery_grants` — kind `commit`,
line 34. Discovered by the regen with no status/note (defaulted to `unmigrated`), which is what made
`--check` exit 1.

**Classification (769755, reviewer, 2026-12-15):**
- category: `privileged_admin`
- status: `unmigrated`
- note: "RED-adjacent, pending reviewer scoping"

Not yet applied to `writers.json` — recorded here so it isn't lost; whoever next runs the regen and
applies the delta (the owner, per §9.4) should carry this classification forward rather than leaving
the default blank note.

## 3. Batch groupings by established pattern

`writer-migration-patterns.md` §8 already gives the authoritative category→status→template map; used
directly rather than re-deriving one:

- **joined** (template: `admin_licenses/service.py::apply_put`, `identity/approval_service.py::confirm`)
  → customer_command (23) + privileged_admin (6, incl. the new writer above — note: an
  `identity/recovery_reconcile.py` commit is plausibly RED-adjacent, not an obvious AMBER copy; that's
  why it's marked "pending reviewer scoping" rather than assigned a batch here).
- **restricted_identity** (template: `connections/rekey.py::rekey`, `identity/invitation_discovery.py::discover`)
  → tenant_job (55) + the sweeper-shaped half of derived_publication (57) + the real-write half of
  platform_maintenance (17).
- **external_effect_saga** (template: `sow/approve.py::_claim`) → best-fit candidates inside
  platform_maintenance: `audit/outbox.py` (2), `email/dispatch.py` (2), `invitations/outbox.py` (1),
  `notifications/sink.py` (1) — post-commit claim-and-deliver shapes, not plain restricted_identity.
- **primitive → exempt** (9 total) needs a caller-dependency map per §8/§9.3 before anyone touches it.
  **Not completed** — grep-by-method-name is unreliable here (common names `.claim(`, `.record(`,
  `.add_version(` collide across unrelated classes); needs a type-aware call-site trace per
  repository class, not a guess. The 9: `consumer_inbox/repository.py::consume`,
  `ingest/repository.py::delete_reservations`, `sandbox/repository.py::claim`,
  `schema_sql/repository.py::add_version`, `temporal/repository.py::{orphan_rebuilds,orphan_regenerates}`,
  `testruns/repository.py::record`, `versioning/repository.py::record`,
  `workflows/repository.py::set_error_reason`.
- **financial** (7, all in `financial_reservations/repository.py` (3), `accounting/ledger/repository.py`
  (2), `metering/repository.py` (2)) — **RED-gated per §10; finance-authority-contract must post first.
  Do not batch-assign these as AMBER.**

### File-level clustering (one builder ≈ one file/cluster, not one function)

- **customer_command** — `request_change/joined.py` (3), `state_machine/service.py` (3),
  `isatvon/edits.py` (2), 14 single-function files.
- **derived_publication** — `llm/repository.py` (15), `workers/knowledge/build.py` (10),
  `workers/llm/store.py` (9), `workers/ingest/parsing.py` (5), `knowledge/service.py` (4),
  `manifests/repository.py` (3), `workers/ingest/relevance.py` (2), `workers/knowledge/bundle.py` (2),
  5 singles.
- **platform_maintenance** — `audit/outbox.py` (2), `audit/repository.py` (2), `audit/security.py` (2),
  `email/dispatch.py` (2), `identity/keycloak_events.py` (2), `notifications/router.py` (2), 5 singles.
- **privileged_admin** — `filetypes/router.py` (2), `identity/service.py` (2), `identity/repository.py`
  (1), `identity/recovery_reconcile.py` (1, the new writer).
- **tenant_job** — `workers/mirror.py` (15, all `_abandon*`/`_note*`/`_settle*` — one shared internal
  saga-compensation shape, strong single-batch candidate), `workers/ingest/master_documents.py` (6),
  `workers/ingest/scan.py` (5), `workers/commit/activities.py` (4), `workers/ingest/attachments.py` (3),
  `workers/isatvon/sub_skills.py` (3), `workers/sandbox/store.py` (3), `workers/staging/runtime.py` (3),
  9 remaining files with 1–2 each. **See §6 — part of this group is already in flight.**

## 4. Canonical commit + Alembic head (checked 2026-12-15, as of commit `249f401e`)

HEAD on `integration/local-20261211` at check time: `249f401e` ("docs: register OKF chunking + SOW
grounding/clarify merge and its four follow-ons"). Confirms bundle A (masters `domain_tags`, incl. its
regression fix `20f6da9a`) and finance-0116 (gateway, not wired) were both merged in already.

Alembic: single head, `0119_project_domain_tags` (down_revision `0117_job_recovery_reconciler`) —
confirmed via `ScriptDirectory.from_config(config()).get_heads()`, offline, no DB touched.

Known doc defect, not fixed: `0119_project_domain_tags.py`'s own docstring still says "NUMBER IS
PROVISIONAL: assign the real next number... at merge time" even though it merged as final at its
provisional number (0118 was never assigned, so no head conflict — just a stale comment on an
already-merged migration). `.claude/rules/shared-files.md` says an already-merged migration is never
hand-edited, so this is logged here rather than touched in place. (Also now tracked independently in
`integration-status.md`'s "Central migration numbering" note, which additionally records that `0118`
is free for the next migration to land.)

## 5. Hosting blockers (as of 2026-12-15, not exhaustive)

- Feature-gate UI dependency on `hosting/staging-readiness` (worktree `.workspace/wt/host`) merging —
  confirmed real and larger than a quick merge: that branch was ~20+ commits ahead of its merge-base
  with integration (`ab747d5e`, itself stale relative to the then-current integration tip) and its own
  history includes a merge commit explicitly noting `RED recovery commit 64b188e7 included: ISOLATED
  here, not accepted` — i.e. it carries RED-pending content that will need splitting out before the
  rest can merge. No PR exists yet for this branch (`gh pr list --search "head:hosting/staging-readiness"`
  → empty) — it hasn't even been opened for review.
- Issue #1346 `[E16.3] Gate Compose boot and rotation on verified Vault delivery` (area:ops, phase:16,
  labeled blocked) — open, blocked by #1382 (boot policy contract, itself open).
- Issue #916 `[WG-34] Serve the Staging UI bundle from a separate origin` (area:frontend, blocked) —
  open, needs an ADR note (refines ADR 0036) before work can start: the Staging UI bundle currently
  runs same-origin-with-cookie via iframe `allow-same-origin`, flagged as a security gap by #861's
  author.
- #826/#827 (other blocked frontend UI issues) were checked for a hosting link and none was found in
  their bodies — not chased further; this was a quick pass, not exhaustive.

## 6. What has already moved since this snapshot

Branch `integration/local-20261211` is being actively worked by multiple sessions tonight; this
snapshot is already behind by at least one merge visible at write-up time: **tenant_job-B**
(`candidate/tenant-job-b-build-certify`, per `integration-status.md`'s own "Merge —
candidate/tenant-job-b-build-certify" entry) landed a 31-entry `writers.json` delta (1 exempt, 30
restricted_identity) against the tenant_job category — i.e. a meaningful chunk of the tenant_job batch
in §3 is no longer unmigrated. Re-run `scripts/writer_inventory.py --check` for current figures before
assigning the remaining tenant_job files; don't treat §1's 55-unmigrated tenant_job figure as current.

This doc intentionally was **not** used as a vehicle to also refresh those figures: at write-up time
`docs/implementation/writers.json` and `docs/security/integration-status.md` both had other sessions'
legitimate uncommitted edits in the working tree, and re-running the regen-then-revert pattern against
a dirty `writers.json` risked discarding that work. Whoever next has a clean tree should refresh §1.
