# Derived-data inventory (M7)

Status of every store that holds something DERIVED from tenant/project/user material. "Lineage" means
the store records what it was derived from and whose authority it was produced under, so deleting or
revoking one source removes exactly its derivatives and an in-flight writer cannot publish afterwards.

| Store | Scope key | Lineage + deletion | Stale-publication fence | Status |
|---|---|---|---|---|
| `llm_derivatives` (LLM answers) | tenant+project+visibility+owner bound INTO the cache key; project-owned row; PRIVATE needs owner (DB CHECK + FK) | `llm_derivative_sources`; document delete/restore/purge retires exact sources (undeclared answers depend on `project_documents`) | per-source epoch + advisory locks; real two-connection PG race (25 rounds) | **enforced (0099)** |
| `llm_inflight` (holds) | key inherits the scope-bound cache key | transient lease | n/a | enforced (inherits) |
| `embedding_cache` (vectors) | tenant + project + visibility (+ owner for PRIVATE) + text hash + model + dims (two partial unique indexes; project-owned FK) | `document_version_id` is the source: delete, restore and purge of a version delete its vectors (`_retire_derived`); `purge_project` and `purge_owner` exist for project removal and erasure | the writer stores a version's vector only while the version is live, under a shared row lock (`put_many`): a late writer after delete/purge stores nothing | **enforced (0112, provisional number)**; existing rows were cleared (regenerable cache) |
| Cognee graph / vector stores | per project dataset | `purge.py::remove_knowledge` → `CogneeAdapter.remove_sources` (per-source item-key filter, unit-tested) → `CogneeBackend.remove` → `cognee.datasets.delete_data` soft mode, vendor-documented to remove only the nodes/edges that item sourced via its own provenance ledger; SBAM's filtering logic is verified, and Cognee's real graph-level per-source removal is now verified too (`test_e5_1_t09_remove_sources_removes_only_that_sources_graph`, `tests/integration/test_cognee_adapter.py`, real Cognee 1.6.5 backend, 2026-12-15: two sources in one dataset, remove one, the other's nodes/edges survive) | none | **enforced and verified against the real backend** |
| Retrieval caches / chunk rankings | in-activity only (`embed` "never stored") | n/a | n/a | not persisted (verified by docstring, not by test) |
| Parsed derived files (md/json) | project-keyed storage keys | purge deletes `derived_keys` | state machine | existing (E4.9) |
| Assistant threads | project + user; `visibility='PRIVATE'` and `owner_user_id = user_id` (DB CHECKs) | bound to the assignment it was written under (`membership_id`, FK `ON DELETE SET NULL`): unassigning retires it, re-assignment never resurrects it; reads treat a stale thread as empty, the next save replaces it. Content has no document source (client-authored chat): no source lineage applies | n/a (owner-only writer, row lock) | **enforced (0111, provisional number)**; stale rows are swept by the erasure/retention batch |
| Assistant drafts | n/a | no such store exists in the schema (threads only) | n/a | not applicable |
| SOW versions / exports / artifacts | project | lineage exists: `SowVersion.knowledge_version_id` → `KnowledgeVersion` (one immutable numbered build, never hard-deleted) → `KnowledgeSource` (one row per `document_version_id` used) → `document_versions`; `SowExport.sow_version_id` FKs the version with its own `sow_sha256`. Freeze-and-keep, not retire-on-delete: a deleted document's passage stays in the frozen OKF bundle (`sow/citations.py`: "source deleted" shown, content kept), no staleness check against later source changes | n/a (frozen by design; `SOW_STALE` is a client-edit-conflict hash check, unrelated to source freshness) | **lineage enforced; open question is whether a deleted document's text should persist indefinitely inside a frozen SOW — policy decision, not a missing-lineage defect** |
| Worker outputs (`llm_calls.output`, manifests) | project | replay cache keyed by workflow/activity | n/a | existing |

Callers: 19 `LlmScope` construction sites. OCR and relevance declare their document-version source;
every other caller takes the conservative project-wide dependency. **No call site sets
`visibility="PRIVATE"` yet**: the mechanism exists and is tested, but no private-owner caller is wired
(the assistant does not use the derivative cache).

Negative isolation tests: cross-project (`test_identical_input_in_another_project_is_asked_again…`),
cross-user private (`test_a_private_answer_is_never_served_to_another_user_or_to_the_project`),
cross-tenant retire (`test_retiring_a_source_of_another_tenant_or_project…`, PG pg05), stale writer
(PG pg02/pg03, client-level race), database constraints (PG pg04).
