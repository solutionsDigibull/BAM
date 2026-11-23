# Spike: incremental Cognee rebuild (delta cognify) (#885)

Split from #421, see `docs/design/llm-cost-control-phase2-split.md` §3. This is a spike only, with no
behaviour change. It answers one question: what does `cognee==1.6.5` (pinned in
`server/workers/pyproject.toml:9`) already skip when a knowledge build runs again?

Cognee paths below are relative to the installed package `server/.venv/Lib/site-packages/cognee/`.

## TL;DR

**A rebuild already only cognifies the delta.** `cognee.cognify` defaults to `incremental_loading=True`.
It skips every data item whose per-item status says this dataset's `cognify_pipeline` already finished.
`cognee.add` dedupes by content hash and only resets that status when the content changes. Our prune
(#450) is targeted: it removes only the items that left the build's scope and never wipes the dataset.
On a steady-state rebuild the LLM work is therefore limited to new or changed documents. The premise in
#885 that `cognify` "re-processes every document" does not hold for 1.6.5 as we call it. The only full
re-processing is deliberate: the reset when the LLM or embedder changes (`build.py:369-373`).

Recommendation: build no delta engine. Pin the behaviour with tests and an explicit argument, and log how
many items were skipped versus processed, so a regression shows up (follow-up issue at the end).

## 1. Does `cognee.add` dedupe? What identifies a document?

- Identity is the **MD5 of the bytes**, scoped to (dataset, owner, tenant). Sources:
  `infrastructure/files/utils/get_file_content_hash.py:18-19` and
  `modules/ingestion/identify.py:31-51` ("the hash IS the identity", `:74-100`). The `Data.id` is a
  random uuid4 minted on the first sight of that hash (`tasks/ingestion/ingest_data.py:301-327`).
- When the bytes are already present, the existing row is updated in place: name, location and
  metadata. `pipeline_status` is cleared only if `content_hash` changed
  (`ingest_data.py:462-516`, `if content_changed: data_point.pipeline_status = {}`).
- `Data.name` is the file stem (`get_file_metadata.py:15-30`, `_derive_basename`). We write
  `<item_key>.md` (`cognee_backend.py:107-113`), so the name is
  `item_key = f"{source_id}_{sha256}"` (`cognee_adapter.py:151-153`).
- Our adapter also dedupes by name before calling Cognee: `CogneeAdapter.add` skips keys already in
  `item_names` (`cognee_adapter.py:219-242`).
- A new masters snapshot gets a new `source_id`, so it gets a new key, but its bytes are
  deterministic: canonical, sorted JSONL with no clock in the bytes (`api/sbam_api/masters/context.py:3`,
  `:155-163`). Cognee therefore matches it to the existing row, renames it, and keeps its status, so
  nothing is re-cognified. The same holds for a re-uploaded document with identical parsed markdown, and
  for `goal.md`.

## 2. Does `cognify` re-process data it already processed?

No, by default:

- `api/v1/cognify/cognify.py:144` sets `incremental_loading: bool = True`, which is passed through at
  `:537`. Our call `cognee.cognify(datasets=[dataset], user=...)` (`cognee_backend.py:126-130`) uses
  that default.
- `modules/pipelines/operations/pipeline.py:146-155`: each run takes all of the dataset's data and
  relies on the per-item skip ("already-processed documents are skipped per item by incremental
  loading, not by this dataset's run history").
- `modules/pipelines/operations/run_tasks_data_item.py:148-215`: the item is resolved by content hash
  and, when `Data.pipeline_status["cognify_pipeline"][str(dataset.id)]` is completed, it yields
  `PipelineRunAlreadyCompleted` and returns without running any task, so no LLM call is made.
  `:239-252` writes `DATA_ITEM_PROCESSING_COMPLETED` only after every task succeeded. An item that
  failed half-way is therefore retried next time, which is what we want.
- Where the state lives: the JSON column `Data.pipeline_status` in Cognee's relational DB (our
  Postgres), keyed by pipeline name and then dataset id. `cognee/modules/cognify/estimator.py:9-11`
  states the same thing ("re-runs skip documents that were already processed").
- Our code already relies on this. The docstring at `build.py:157-161` says "Cognee skips documents it
  already processed", which is why a model or embedder change forces a dataset reset.

## 3. Does our prune defeat incrementality?

No. `build.py:394` calls `adapter.prune(scope, keep)` with `keep` set to the keys of this build's
documents plus its context (masters, master documents, goal). `CogneeAdapter.prune`
(`cognee_adapter.py:244-254`) removes only `present - keep`, one `datasets.delete_data` per stale item
(`cognee_backend.py:115-124`). Items that are still in scope keep their `Data` row, their
`pipeline_status`, and their graph and vector output. The dataset is wiped (`delete_dataset`, which is
`datasets.empty_dataset`) only when the extraction fingerprint changed (`build.py:157-176`, `:369-373`).
That case is intentional and rare.

Ordering note: adds run before prune (`build.py:376-394`). A renamed identical-bytes row (for example a
new masters snapshot) therefore already carries the new key when prune runs, and is not deleted.

## 4. What "cognify only changed documents" costs and risks (as it already works)

- **Available APIs:** `datasets.list_data`, `datasets.delete_data(dataset_id, data_id, mode="soft")`,
  `cognee.add`, `cognee.cognify(..., incremental_loading=True)`. `cognify(data=...)` can also target
  selected rows (`pipeline.py:147-150`, `get_selected_dataset_data`), but the per-item skip already
  gives the same result.
- **Removed or changed document:** a changed document is a new `DocumentVersion`, so it has a new
  `source_id` and sha and therefore a new key. The new bytes become a new `Data` row and are the only
  ones cognified. The old row is pruned. `delete_data` (`api/v1/datasets/datasets.py:218-300`) runs
  under the dataset lock. With ACL on (we require it, see `preflight.py:31`), it deletes only the nodes
  and edges that **no other data item in the dataset owns** (`modules/graph/methods/get_data_related_nodes.py:12-32`,
  `delete_data_nodes_and_edges.py:32-90`), from both the graph and the vector store. A graph marked for
  graph provenance takes `delete_by_document` instead (`try_delete_data_by_graph_provenance.py:10-30`).
- **Consistency risks that remain:**
  1. *Entity merges across documents.* Entity ids are name-based (`Entity.id_for(node.name)`,
     `modules/graph/utils/expand_with_nodes_and_edges.py:112-128`; `infrastructure/engine/utils/generate_node_id.py:4-5`).
     An entity extracted from documents A and B is one node, and the ledger keeps it while B still owns
     it. Its `description`, and the embedding of that description, may still be the text that the
     removed document A wrote (`expand_with_nodes_and_edges.py:88-108` takes the first writer within
     a run, and the upsert across runs overwrites). The result is **stale text on a surviving node,
     not an orphan**.
  2. *Identical bytes under two sources* (two document versions, or a document and a master document,
     with byte-identical markdown) share one `Data` row whose name is the last added key. This is safe
     with our add-then-prune order, but costs one extra `add` round trip per build. It adds no LLM cost.
  3. *Partial failure.* An item whose cognify failed has no completed status, so the next build
     re-runs it. This is correct, and it is the only re-processing outside the fingerprint reset.
  4. Points 1 and 2 can only be observed with real Cognee and a real model. The fake backend
     (`server/tests/cognee_fake.py:54-56`) has no graph semantics.

## 5. Recommendation

**(a) Now, small and safe: keep the design and pin it.**
- Pass `incremental_loading=True` explicitly in `CogneeBackend.cognify` (`cognee_backend.py:130`), so a
  Cognee upgrade that changes the default cannot silently turn every rebuild into a full one.
- Count the `PipelineRunAlreadyCompleted` and `PipelineRunCompleted` results that `cognify` returns,
  and log `skipped` / `processed` per build next to `items pruned`. Optionally record them in the
  coverage report.
- Add fake-backend tests that pin the delta selection SBAM controls: which keys are added, which are
  pruned, and that `delete_dataset` runs only on a fingerprint change.

**(b) Larger design (a per-document graph cache, or our own delta bookkeeping): do not do it.** Cognee
already keeps per-item state, and duplicating it would create a second source of truth that can drift.
Look at stale shared-entity text (risk 1) only if the staging run shows it matters for the OKF bundle.
Even then, the fix belongs in a re-description pass, not in delta selection.

**Expected saving:** compared with today, close to zero extra tokens, because the saving already
happens. A steady-state rebuild costs the LLM calls (graph extraction plus a summary, for each chunk) of
the **new or changed** documents only. A rebuild with nothing changed costs no LLM tokens; only the
per-item hash lookups and the graph page count run. Compared with what #885 assumed (a full
re-cognify), the saving is about (unchanged documents ÷ all documents) of the cognify cost, which is
typically more than 90% after the first build. Part (a) protects that saving. It does not add to it.

**How to verify:**
- *Mocked LLM (CI):* fake-backend tests for the add and prune key sets and the reset rule. A unit test
  that `CogneeBackend.cognify` passes `incremental_loading=True`, using a monkeypatched `cognee`
  module. A test that the skipped/processed counts are logged from canned run-info objects.
- *Real Cognee and model (staging, recorded once):* build v1 with N documents, then v2 unchanged, then
  v3 with one document replaced. Check that v2 makes 0 LLM calls (Bifrost/Langfuse count). Check that
  v3's calls cover only the replaced document. Compare node and edge counts of v3 against a fresh full
  build of the same set, and list the shared entities whose `description` came from the replaced
  document (risk 1).

## Proposed follow-up issue

**Title:** `[llm] Pin Cognee incremental cognify and report skipped/processed items (from #885)`

Body:

> The #885 spike (`docs/research/cognee-delta-cognify-spike.md`) found that `cognee==1.6.5` already
> cognifies only new or changed items (`incremental_loading=True` by default, per-item
> `Data.pipeline_status`), and that our prune (#450) is targeted. This issue pins that behaviour and
> makes it visible. It builds no delta engine.
>
> Blocked by: none.
>
> **Acceptance criteria**
> - `CogneeBackend.cognify` passes `incremental_loading=True` explicitly.
> - Each build logs `cognify items` with `processed` and `skipped` counts (from `PipelineRunCompleted` /
>   `PipelineRunAlreadyCompleted`), tenant and project ids and the correlation id.
> - A full reset (`delete_dataset`) still happens only when the extraction fingerprint changes.
> - One recorded staging run (in the PR): v1 with N documents, v2 unchanged with 0 LLM calls, v3 with one
>   document replaced and calls only for that document; node and edge counts of v3 against a fresh full
>   build; any shared entity whose description still comes from the removed document is listed.
>
> **Test cases**
> - `test_e885_t01_cognify_passes_incremental_loading`: the backend calls `cognee.cognify` with
>   `incremental_loading=True` (monkeypatched `cognee`).
> - `test_e885_t02_unchanged_rebuild_adds_and_prunes_nothing`: fake backend, a second build with the
>   same documents makes no `add` (new key) and no `remove`.
> - `test_e885_t03_replaced_document_prunes_only_old_key`: one document version replaced, so only its
>   old key is removed and only its new key is added.
> - `test_e885_t04_new_masters_snapshot_same_bytes_not_pruned`: a new snapshot id with identical
>   JSONL leaves the dataset's processed items untouched.
> - `test_e885_t05_fingerprint_change_resets_dataset`: `delete_dataset` runs only on a fingerprint
>   change.
> - `test_e885_t06_skipped_processed_counts_logged`: canned run-info results produce the right counts.
> - `manual`: the staging run above.
