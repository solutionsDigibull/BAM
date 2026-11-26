# Relevance v2 spike (#1016, ADR 0046)

Scores parsed documents by cosine similarity between the project goal and each chunk, and compares that with the
stored LLM relevance (#802). The numbers in [ADR 0046](../../docs/adr/0046-embedding-relevance.md) come from here.

- `spike.py` runs **inside `sbam-worker-ingest-1`**. It uses the real `okf.build_chunks`, `StorageBackend` and the
  Bifrost `sbam-embed` alias. It reads the database and storage only, and never runs the LLM again.
- `analyse.py` runs anywhere with Python 3. It prints numbers and ids only.
- `labels.json` holds the content labels used for ADR 0046 (the first 6 hex of each version's doc.md sha256).

```bash
docker cp spikes/relevance-v2/spike.py sbam-worker-ingest-1:/tmp/spike.py
# counts and an upper-bound cost, no model calls
MSYS_NO_PATHCONV=1 docker exec sbam-worker-ingest-1 python /tmp/spike.py dry "<project>" "<project>" ...
# embeds every distinct chunk and goal once (about $0.003 for 39 documents)
MSYS_NO_PATHCONV=1 docker exec sbam-worker-ingest-1 python /tmp/spike.py run "<project>" "<project>" ...
MSYS_NO_PATHCONV=1 docker cp sbam-worker-ingest-1:/tmp/spike_out.json ./spike_out.json
python spikes/relevance-v2/analyse.py spike_out.json spikes/relevance-v2/labels.json 0.45 0.40
```

`spike_out.json` holds 150-character snippets of the documents. Keep it local and never commit it.

Label by **content**, not by project. A test project can hold documents from several domains.
