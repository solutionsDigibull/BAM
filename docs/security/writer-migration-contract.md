# Writer-migration contract (RED, reviewed once — conforming batches are pre-authorized)

Status: ACCEPTED (substitute RED reviewer 518a07, 2026-12-12). Baseline `e041785e`, head `0113`.
**Implementation-pattern spec APPROVED ONCE (RED a37f03, 2026-12-12): `writer-migration-patterns.md`** —
the binding security shape each status must have (DB identity, in-transaction authority recheck, isolation/
RLS, the TARGET-LOCK-PROTOCOL + revocation serialization, atomic business/audit/journal/outbox, idempotency
/unknown-commit, commit-first saga + publication fencing, the required positive/negative/concurrency tests,
and the evidence bar). A writer conforming to its status pattern there is AMBER; deviations and new authority
boundaries are RED (that doc §10).
Purpose: bring the 260 unmigrated writers (`scripts/writer_inventory.py`) under the write authority WITHOUT a
per-writer RED review. A migration that CONFORMS to the pattern for its category below is AMBER — build it,
run `writer_inventory.py --check` + a PG acceptance test, send me the `writers.json` delta (I apply it; builders
never hand-edit writers.json). Only the EXCEPTIONS listed as RED come to me individually.

## The five target statuses (from the existing migrated writers — copy their shape)
- **joined** — the writer's no-commit apply-path runs inside a `JoinedCustomerCommand` via `run_joined(...)`;
  the command owns the single transaction + journal. Template: `admin_licenses/service.py::apply_put`,
  `identity/approval_service.py::confirm`.
- **restricted_identity** — runs under a fixed restricted LOGIN (a background JOB/platform principal), not a
  human session. Template: `connections/rekey.py::rekey`, `identity/invitation_discovery.py::discover`.
- **exempt** — not a real DB writer, or a read-only commit / platform-internal / test helper. REASON REQUIRED.
  Template: `analytics/posthog.py::send` (OTel counters), `core/job_command.py::run_job_activity` (the adapter).
- **external_effect_saga** — a post-commit external effect (e.g. a Temporal signal) sent after the row commits,
  outside the lock, exactly-once via a claim. Template: `sow/approve.py::_claim`.
- **primitive** → almost always **exempt**, reason "repository primitive; protected by its joined-command
  callers" — a repository method that only ever runs inside an already-authorized joined/restricted writer.

## Pre-authorized patterns per category (AMBER — no per-writer RED)
| Category | Count | Pattern (conforming = AMBER) |
|---|---|---|
| **privileged_admin** | 39 | `joined` via `run_joined`, purpose `privileged_admin`. Same shape as the approval/invitation writers already migrated. Add a PG acceptance test (authz-first: unauthorized ⇒ 0 writes). |
| **customer_command** | 36 | `joined` via `run_joined`, purpose `command`. If it has a post-commit external effect, use `external_effect_saga` with an exactly-once claim. |
| **tenant_job** | 82 | `restricted_identity`: run under the tenant_job LOGIN (like `discover`/`drive_tenant`). No human actor; the committed fact + tenant fence is the authority. |
| **derived_publication** | 56 | `restricted_identity` via `fenced_rerun`/`run_fenced` (job/run-lineage fence), the pattern both already-migrated examples (`build/manifest.py`, `build/workflow_manifest.py`) actually use — correction 2026-12-15 (builder 5b56e6): this row previously said to reuse "the existing retire-by-source + source-epoch fence (the `llm_derivatives` machinery)", but the `llm_derivatives` machinery itself (`llm/store.py::put_derivative`, `llm/repository.py::put`/`_record_sources`/`retire_sources`) is still `unmigrated`, so it was never a usable template. A per-tenant JOB-LOGIN sweeper (no human actor, committed fact + tenant fence is the authority) is also `restricted_identity` under this same row, same shape as `tenant_job`. |
| **platform_maintenance** | 17 | `restricted_identity` (platform LOGIN) for real writes; `exempt` with a reason for housekeeping/OTel/external. |
| **primitive** | 14 | `exempt`, reason = "repository primitive, protected by its joined-command callers" — AFTER confirming every caller is a migrated writer. |

## RESERVED FOR RED (route to 518a07 individually — do NOT self-migrate)
- **authority (9)** — these writes GRANT or mutate authority (session/credential/epoch/grant/role). Each is a
  critical security decision: send me the writer + its classification (real authority write vs adapter/primitive)
  and the proposed migration; I review each. Several sit in `identity/` (session_gate, authentication_commit,
  revocation, session_transactions/mutations, enrollment).
- **financial (7)** — the finance authority CONTRACT is not yet written. The first financial writer needs that
  contract (RED); once I post it, conforming financial writers become AMBER. Until then, hold financial.
- **Any NEW authority routine, SECURITY DEFINER function, grant/exposure change, or RLS change** inside any
  migration — RED, regardless of category. A migration that only CALLS existing routines and adds no grant is AMBER.

## Conformance checklist (every migrated writer, before the delta comes to me)
1. `writer_inventory.py --check` shows it moved off `unmigrated` to the correct status.
2. A PG acceptance test in the existing style: unauthorized/ revoked/ cross-tenant ⇒ 0 writes; authorized ⇒ one.
3. No new migration unless truly needed; if so, ask 518a07 for the next number (head is 0113) — central sequencing.
4. The `writers.json` delta (name → category/status/note) sent to 518a07; never hand-edited by the builder.
5. No hand-edit of a reviewed authority routine, grant, or RLS policy without RED.
