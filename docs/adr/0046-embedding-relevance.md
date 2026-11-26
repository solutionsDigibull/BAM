# 0046 — Document relevance by embedding similarity: best-chunk cosine to the goal, cached tenant-scoped vectors, behind `RELEVANCE_METHOD`

- Status: Accepted
- Date: 2026-11-25
- Related: issue #1016 (Relevance v2, this is its B1 spike), #802 (relevance today), #1009 / #1010 (`MAX_INPUT_CHARS`,
  spreadsheet chunking), #420 and #777 (Cognee metering), ADR 0015 (LLM gateway), ADR 0018 (LLM wrapper)

## Context

Relevance today (#802, `server/workers/sbam_workers/ingest/relevance.py`) asks an LLM (`sbam-relevance`, prompt
`score-relevance`) to judge the first 16,000 characters of each parsed document against the project goal. It returns
one level, a score and a reason, with no evidence, and a goal change costs one LLM call per document. The same text
is embedded again later by SOW ranking (`sow/context.py`) and by Cognee. #1016 proposes scoring by embedding
similarity instead. A first spike on synthetic data (handoff comment on #1016) gave AUC 0.946. This ADR records the
spike on the real local data and the decisions it supports.

### The spike (real data, local stack, 2026-11-25)

Harness: `spikes/relevance-v2/` (`spike.py` runs in `worker-ingest` with the real `okf.build_chunks`,
`StorageBackend` and Bifrost `sbam-embed`; `analyse.py` prints the numbers below). Read-only on the database and
storage. The LLM was not run again: the stored `DocumentRelevance` rows are the baseline.

- **Documents.** 18 parsed PFMEA-pack spreadsheets (the Innotech pack, 18 xlsx), present in two projects with two
  different PFMEA goals (182 and 143 characters), so 36 stored LLM scores. 13 negatives from other domains: an RFQ
  quoting pack (eml, pdf, docx, 2 xlsx; same manufacturing industry) and a sales-lead pack (md, csv). 8 *adjacent*
  documents: a PFMEA scoring and action-tracking pack from another company (5 md, 3 master-data csv).
- **Labels are by content, not by project.** The test project picked as "other domain" turned out to hold the
  sales-lead pack, the adjacent PFMEA pack and a copy of the RFQ pack. Labelled by project, the AUC was 0.80; that
  number measured the labelling, not the method.
- **Embedding.** 738 distinct chunks and 4 goals, each embedded once: 130,522 tokens, **$0.0026**,
  `text-embedding-3-small`, 1536 dimensions. Chunks are `okf.build_chunks` (cells grouped to `CELL_CHUNK_CHARS`), each
  input capped at `MAX_INPUT_CHARS` by the same rule as `llm/embed.py`.

Separation of the pack from the other domains, against each goal (AUC; balanced accuracy at the best cut):

| Score | Goal 1 AUC | Goal 2 AUC | Balanced accuracy (goal 1 / goal 2) | Agreement with LLM: HIGH vs rest / LOW vs rest (AUC) |
|---|---|---|---|---|
| **top-1** (best chunk) | **0.979** | **0.991** | 0.972 / 0.972 | **0.858 / 0.853** |
| top-3 mean | 0.966 | 0.996 | 0.934 / 0.972 | 0.654 / 0.714 |
| top-5 mean | 0.953 | 0.979 | 0.934 / 0.962 | 0.615 / 0.670 |
| mean of all chunks | 0.932 | 0.940 | 0.934 / 0.962 | 0.465 / 0.527 |

Cosine ranges (top-1, goal 1): pack 0.296–0.609 (mean 0.497), other domains 0.084–0.386 (mean 0.286), adjacent pack
mean 0.483.

With the cut-offs chosen below (top-1; HIGH ≥ 0.45, MEDIUM ≥ 0.40):

| Stored LLM level ↓ / embedding level → | HIGH | MEDIUM | LOW |
|---|---|---|---|
| HIGH (26) | 25 | 1 | 0 |
| MEDIUM (2) | 2 | 0 | 0 |
| LOW (8) | 3 | 3 | 2 |

- Exact agreement 27/36. The LLM's HIGH is never an embedding LOW.
- All 13 other-domain documents are LOW under both goals; the adjacent pack is 5 HIGH, 1 MEDIUM, 2 LOW.
- **Stability.** The same 18 documents against the two PFMEA goals: the LLM changed its level for **7**, the embedding
  for **2** (mean top-1 change 0.030).
- **Beyond 16,000 characters.** 7 of the 18 documents are longer than 16k. Reading them whole changed no level in this
  pack: every best match is in the first 16k. Whole-document scoring is kept for correctness (a long document whose
  relevant part is late is scored on that part; test T01 of #1016 covers it), not because this pack needed it.

**The three worst disagreements** all are the LLM reading the goal's wording literally, where the embedding measures
the subject:

1. A **control plan** (30,913 characters), goal 2: LLM LOW/20, embedding HIGH (0.514, best match on the `PCP` sheet).
   A control plan lists the same process steps and characteristics as a PFMEA; goal 2 does not name control plans,
   goal 1 does.
2. Another **control plan** (30,066 characters): LLM LOW/10 under goal 2 and MEDIUM/56 under goal 1, embedding HIGH
   under both (0.491, 0.483). The LLM's level moved with the goal's wording; the document did not change.
3. An **8D report**, goal 2: LLM LOW/10, embedding HIGH (0.462, the `8D report` sheet). Goal 1 names "8D reports",
   goal 2 does not.

### Where the embeddings come from today

- `llm/embed.py` (`sbam-embed`) is used by SOW ranking (`sow/context.py` via `sow/generate.py`) and by ISATVON
  (`isatvon/macros.py`, `isatvon/sub_skills.py`). It writes no `llm_calls` row.
- **Cognee does not pass through `llm/embed.py`.** Nothing in `knowledge/` imports it. Cognee embeds through LiteLLM
  straight to `EMBEDDING_ENDPOINT=http://bifrost:8080/v1` (`compose/compose.yaml`, model `openai/sbam-embed`). On the
  local stack, 10 knowledge builds left 284 `sbam-knowledge` rows in `llm_calls` and **no embedding row**: Cognee's
  embeddings are not metered either (#420's callback records only its chat calls).
- Bifrost has no embedding cache configured (`compose/bifrost/config.*.json`), and a gateway cache would not be
  tenant-scoped.
- The database image is `postgres:16-alpine` without pgvector; unit tests run on SQLite.

## Decision

1. **Score = best-chunk cosine.** Relevance is the cosine similarity between the goal's embedding and the
   document's best-matching chunk (top-1), over **all** chunks of `doc.md` built by `okf.build_chunks`. Top-1 is the
   only variant that both separates domains (AUC 0.979–0.991) and agrees with the LLM's levels (AUC ≈ 0.86).
   Averages over more chunks dilute a document whose relevant part is one sheet.
2. **Levels.** HIGH ≥ **0.45**, MEDIUM ≥ **0.40**, LOW below. These are constants next to the scorer, valid for
   `text-embedding-3-small` at 1536 dimensions only. A different embedding model needs a new calibration with
   `spikes/relevance-v2` before it is used.
3. **`score` (0–100) stays inside `RELEVANCE_BANDS`.** With `c` the top-1 cosine clamped to 0..1:
   - LOW: `floor(33 × c / 0.40)` (0–32);
   - MEDIUM: `34 + floor(32 × (c − 0.40) / 0.05)` (34–65);
   - HIGH: `67 + floor(33 × min(1, (c − 0.45) / 0.20))` (67–100; 0.65 and above is 100; the highest cosine seen was
     0.609).
   The mapping is monotonic, so the score orders documents the way the cosine does.
4. **`reason` without an LLM.** `Best match in <location> (similarity 0.51): <snippet>`, cut to 200 characters.
   `<location>` comes from the chunk's OKF `Location` (`sheet PCP, cell D3`, `page 3`, `line 12`, or `the document`).
   The snippet is the chunk's text with whitespace collapsed. The goal's text is never put in the reason.
5. **Evidence.** The top 3 chunks: OKF location, a snippet of at most 150 characters, and the similarity (0..1, 3
   decimals). This needs the contract change in B2 (`method`, `embed_model`, `evidence` on `DocumentRelevance`, all
   optional so stored rows stay valid).
6. **Behind a flag.** `RELEVANCE_METHOD = "llm" | "embedding"`, a worker setting, default `"llm"`. With `"llm"`,
   behaviour is exactly today's (#802), byte for byte. Rollback is setting it back to `"llm"`.
7. **Re-scoring.** In embedding mode, a stored score is kept only if its `method` is `embedding`, its `embed_model` is
   the configured one and its `goal_sha256` is the current goal's. Anything else is scored again. A goal change
   embeds only the goal (one call); chunk vectors come from the cache.
8. **A tenant-scoped vector cache in Postgres, at the `llm/embed.py` client layer.**
   - Table: tenant_id, text_sha256, model, dims, vector, document_version_id (nullable), created_at.
     Unique on (tenant_id, text_sha256, model, dims). Tenant-filtered like every other table.
   - The vector is stored as `bytea` (float32 little-endian, 6 KiB at 1536 dimensions), not pgvector. pgvector is not
     in the image, SQLite tests must run it, and similarity is computed in Python over one document's chunks, so no
     vector index is needed. The spike's 738 chunks would take about 4.4 MB.
   - `embed.py` gets a cached path: a hit makes no call; a miss calls once and stores the vector.
   - The key uses the configured model and dimensions. A response from another model is used but not stored, so
     vectors from different models are never mixed.
   - Relevance and SOW ranking use the cached path, so chunk text embedded at ingestion is not embedded again for the
     SOW.
9. **Purge.** A version's vectors are deleted with its derived files.
10. **Cognee is not changed in #1016.** Its embeddings stay a second, uncached call. Options for a follow-up issue:
    - (a) keep it, the cheapest: embeddings cost about $0.003 for this 39-document set;
    - (b) a Cognee embedding engine that calls the cached `llm/embed.py` path, which also brings Cognee's embeddings
      into `llm_calls`;
    - (c) a caching shim between Cognee and Bifrost, keyed by a tenant header.
    (b) is the recommended follow-up, together with metering Cognee's embedding calls.

### The #1016 rules this decision keeps

- Parsing is never blocked. An embedding failure (402, timeout, no credit) leaves the document `PARSED` and relevance
  unset and retryable, exactly as an LLM failure does today.
- Model pinned to `text-embedding-3-small`, 1536 dimensions. A change is a cache miss and a re-score, never a mix.
- Cache and vectors are tenant-scoped: identical text in two tenants is two rows.
- The new step in `DocumentIngestion` is behind `workflow.patched("1016-embed-relevance")` if the workflow's history
  changes, with a replay test. `ProjectPipeline` is not touched.
- Embeddings go only through the `sbam-embed` alias; files only through `StorageBackend`.
- No document text, file name or goal is logged. Evidence snippets are at most 150 characters.

## Rejected options

- **Keep the LLM and raise `MAX_DOCUMENT_CHARS`.** The cost grows with document size, there is still no evidence, a
  goal change still costs a call per document, and the level moves with the goal's wording (7 of 18 above).
- **Top-3, top-5 or the mean over all chunks.** They separate domains about as well but agree far less with the LLM
  (AUC 0.47–0.71): one relevant sheet in a long workbook is averaged away.
- **An LLM pass over the MEDIUM band.** More cost and a second code path. Revisit only if users report MEDIUM as
  unhelpful.
- **pgvector.** Not installed, not needed for per-document similarity, and not available to the SQLite unit tests.
- **A cache in Bifrost.** None is configured, and it would not be tenant-scoped.

## Consequences and risks

- **Adjacent domains score HIGH.** A PFMEA pack from another company scored 5 HIGH out of 8. Relevance measures the
  subject, not whether the file belongs to this customer, so it stays advice, never a filter.
- **Master-data CSVs score lower.** Short code tables carry little meaning: the adjacent pack's three CSVs average 0.37
  against 0.55 for its documents. Some in-domain master data will show LOW. The evidence snippet shows the FDE why.
- **Cut-offs depend on the goal and the model.** They come from two PFMEA goals in one industry, with 39 distinct
  documents. Re-check them with the harness when a project in another domain gives odd levels, and always when the
  embedding model changes. `goal_sha256` and `embed_model` on each score make a stale score visible.
- **Embedding spend is metered (#1124).** Every `llm/embed.py` call writes an `sbam-embed` row in `llm_calls`, and
  budgets check it first. Cognee's engine goes through the same cached path (`knowledge/cognee_embed.py`, option b).
- **Cognee rarely hits relevance's vectors.** Cognee chunks the whole `doc.md` with its own chunker, relevance embeds
  `okf.build_chunks` blocks, so cross-hits are about zero. Cognee's hits come from its own repeats: a rebuild or
  retry, the same document in another project of the tenant, repeated search queries. Its vectors carry no document
  version, so the per-version purge leaves them (like a goal's vector).
- **The LLM path stays.** `RELEVANCE_METHOD=llm` is the default until the team switches it. Both paths store the same
  `DocumentRelevance`; `method` tells them apart.
