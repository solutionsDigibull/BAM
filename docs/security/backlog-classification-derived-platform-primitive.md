# derived_publication (56) / platform_maintenance (17) / primitive (14): first-pass classification (builder 10e850, 2026-12-13)

PROPOSAL, nothing migrated. Method limit (be explicit): callers below come from an AST pass by SIMPLE name, so generic names
(`record`, `add`, `put`, `extend`, `release`, `claim`) collide across classes and inflate caller counts. **No primitive may be marked exempt from this
map**; each needs a qualified (import-resolved) call-graph proof first (contract §9.3). Items marked V = needs that verification.

## derived_publication (56)
| group | members | proposed | notes |
|---|---|---|---|
| llm derivative repository (publication fence lives here) | `llm/repository.py::{put, put_many, _record_sources, retire_sources, purge_versions, purge_project, purge_owner, delete_unused_derivatives, invalidate, insert, extend, hit}` + router `invalidate` | repository primitives (V) -> exempt IF every caller is a migrated writer; the sweep (`derivative_sweep`, `delete_unused_derivatives`) -> restricted_identity per tenant | source-epoch fence is in SQL; confirm `put` rejects a superseded epoch with a PG test |
| llm admission/budget slots | `llm/repository.py::{reserve, release, claim}`, `W/llm/store.py::{reserve, release, release_reservation, claim, extend, alert, add}`, `W/llm/embed.py::put` | **FINANCIAL-adjacent: HOLD** (finance contract) | reservations/quotas are finance authority, not publication |
| worker derivative stores | `W/llm/store.py::{derivative, put_derivative}`, `W/ingest/{parsing,relevance}.py::*`, `W/knowledge/build.py::*`, `knowledge/bundle.py::_finish`, `knowledge/service.py::{finish_version, record_source, _commit_rebuild, _request_cancel_once}` | **Bar 2** (run business/derived state, A8/ruling) | wait for the lineage candidate; `_commit_rebuild`/`_request_cancel_once` are already inside the joined knowledge commands (verify -> joined) |
| manifests / registry | `manifests/repository.py::{record, record_stage, record_workflow_gate}`, `W/build/{manifest,workflow_manifest}.py`, `registry/repository.py::upsert_registry` | repositories (V) + Bar 2 for the build callers; `upsert_registry` = platform sync (check caller `registry/sync.py`) | |
| ingest sweep | `ingest/derived_sweep.py::sweep_derived_files` | restricted_identity, per-tenant iteration (same as `start_stale_waiting`) | file sweep + epoch fence |
| artifacts | `artifacts/repository.py::index` | repository primitive (V) | callers: export/isatvon builds |
| cognee adapters | `W/knowledge/cognee_{adapter,backend}.py::add` | likely NOT DB writers (external knowledge-graph add; 165 "callers" is name collision) -> exempt with reason after reading | V |

## platform_maintenance (17)
| member | proposed | notes |
|---|---|---|
| `audit/outbox.py::{dispatch_pending, work}` | restricted_identity (Bar 1) per tenant via `platform_jobs.run_per_tenant` | idempotent delivery bookkeeping; verify no live business mutation |
| `email/dispatch.py::{_claim, _deliver}` + `email/repositories/outbox_retention.py::purge_finished` | restricted_identity; the drain must iterate tenants under routing (like ingest sweep) | V: does `drain_outbox(mirror.sessions())` work under routing today? |
| `identity/keycloak_events.py::{import_keycloak_events, ..._platform}` | platform routine path (reviewed `platform_sql`); `_platform` = restricted_identity | the non-platform twin is legacy |
| `ingest/repository.py::delete_reservations` | already used by `ingest/cleanup.py` (restricted_identity) -> primitive exempt after V | |
| `temporal/repository.py::{orphan_rebuilds, orphan_regenerates}` | likely SELECT-only helpers (flagged by `.add`/flush naming) -> exempt with reason after reading | V |
| `notifications/{intent.py::append_intent, repository.py::mark_read, router.py::read_*, sink.py::send}` | `append_intent` inside `run_job_activity` (covered); `read_*`/`mark_read` = holder's own private read-state (PRIVATE principal, customer_command-shaped joined); `sink.send` = notification delivery (restricted) | V each |
| `audit/security.py::{denied, event}` | audit emission on a separate session; classify restricted_identity or exempt-with-reason (audit append is the mechanism, not a business write) | decision for reviewer |
| `schema_sql/repository.py::add_version`, `projects/repository.py::remove`, `workflows/repository.py::set_error_reason`, `sandbox/repository.py::claim`, `consumer_inbox/repository.py::consume` | repository primitives (V) | `consume` belongs to the finance/consumer-inbox path |
| `A/audit/repository.py::{record, enqueue}`, `db/repository.py::{add, _flush}`, `{builds,certifications,testruns,versioning}/repository.py::record`, `invitations/outbox.py::enqueue` | primitives: the audit/outbox append machinery used by EVERY migrated writer -> exempt "repository primitive, protected by its joined/job callers" | needs the qualified caller proof; expect all callers to be writers or tests |

## primitive (14): same rule. Do the qualified call-graph proof once (script `tools` TODO) and exempt in one delta; anything with a non-writer caller stays.

## Next actions (no questions needed)
1. Qualified call-graph script (import-resolved) -> prove/refute each primitive; send the exempt delta.
2. After the lineage candidate is reviewed: Bar 2 slices in this order: pipeline_state -> ingest workers -> knowledge -> isatvon/build.
3. Finance-adjacent llm reservation writers: leave held, with the explicit reason (finance contract), not "no caller".
