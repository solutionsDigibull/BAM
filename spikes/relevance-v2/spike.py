"""B1 spike for #1016: embedding relevance on the real local data. Read-only on the DB and storage.

Runs inside sbam-worker-ingest-1 (it has the real okf chunker, StorageBackend and settings).
  docker cp spikes/relevance-v2/spike.py sbam-worker-ingest-1:/tmp/spike.py
  MSYS_NO_PATHCONV=1 docker exec sbam-worker-ingest-1 python /tmp/spike.py dry "<project>" ...
      counts only, no model calls (prints an upper-bound cost)
  MSYS_NO_PATHCONV=1 docker exec sbam-worker-ingest-1 python /tmp/spike.py run "<project>" ...
      embeds every distinct chunk and goal once through Bifrost `sbam-embed`, writes /tmp/spike_out.json
Never prints document text or file names. The out file keeps 150-character snippets for the analyst:
keep it local, never commit it.
"""

import asyncio
import hashlib
import json
import math
import sys

import httpx
from sqlalchemy import text as sql

from sbam_api.storage.factory import make_backend
from sbam_workers import mirror
from sbam_workers.knowledge import okf
from sbam_workers.knowledge.derivatives import derivatives_of
from sbam_workers.llm.embed import BATCH, EMBED_ALIAS, MAX_INPUT_CHARS
from sbam_workers.settings import WorkerSettings

PROJECTS: list[str] = []  # from the command line
PRICE_PER_MTOK = 0.02  # text-embedding-3-small


class V:  # the attributes derivatives_of reads
    def __init__(self, row):
        self.__dict__.update(row)


def load():
    s = mirror.sessions()()
    rows = s.execute(sql("""
        select v.id, v.tenant_id, v.project_id, v.derived_md_key, v.derived_json_key, v.relevance,
               p.name as project, p.goal, d.title
        from sbam.document_versions v join sbam.projects p on p.id = v.project_id
        join sbam.documents d on d.id = v.document_id
        where p.name = any(:names) and v.state in ('PARSED', 'DELETED') and v.scan_status = 'CLEAN'
          and v.derived_md_key is not null order by p.name, v.created_at"""),
        {"names": PROJECTS}).mappings().all()
    return [dict(r) for r in rows]


def chunks_of(storage, row):
    found = derivatives_of(V(row))
    md = storage.get(found["doc.md"].storage_key)
    js = storage.get(found["doc.json"].storage_key) if "doc.json" in found else None
    doc = okf.Doc(row["id"], md.decode("utf-8", errors="replace"), found["doc.md"].sha256,
                  okf.parse_blocks(js))
    chunks, _ = okf.build_chunks(doc)
    offsets, pos = [], 0
    for c in chunks:
        offsets.append(pos)
        pos += len(c.text)
    return doc.text, chunks, offsets


async def embed_all(settings, texts):
    url = f"{str(settings.bifrost_url).rstrip('/')}/v1/embeddings"
    vecs, tokens = [], 0
    async with httpx.AsyncClient() as client:
        for start in range(0, len(texts), BATCH):
            batch = [t[:MAX_INPUT_CHARS] for t in texts[start:start + BATCH]]
            r = await client.post(url, json={"model": EMBED_ALIAS, "input": batch}, timeout=120)
            r.raise_for_status()
            body = r.json()
            tokens += int((body.get("usage") or {}).get("prompt_tokens") or 0)
            model = body.get("model")
            vecs.extend(d["embedding"] for d in sorted(body["data"], key=lambda d: d["index"]))
    return vecs, tokens, model


def cos(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def main(mode):
    settings = WorkerSettings()  # type: ignore[call-arg]
    storage = make_backend(settings)
    rows = load()
    docs, texts = [], {}
    seen = set()
    kept = []
    for r in rows:
        if (r["project"], r["derived_md_key"]) in seen:
            continue  # the same parsed text twice in one project
        seen.add((r["project"], r["derived_md_key"]))
        try:
            full, chunks, offsets = chunks_of(storage, r)
        except Exception:
            continue
        kept.append(r)
        ext = (r["title"].rsplit(".", 1)[-1].lower() if "." in r["title"] else "?")
        d = {"id": str(r["id"]), "md": r["derived_md_key"][-64:], "project": r["project"], "ext": ext, "chars": len(full),
             "llm": r["relevance"], "goal_sha": hashlib.sha256((r["goal"] or "").encode()).hexdigest(),
             "chunks": [{"loc": c.location.model_dump(exclude_none=True), "off": o, "len": len(c.text),
                         "sha": hashlib.sha256(c.text.encode()).hexdigest(), "snip": " ".join(c.text.split())[:150]}
                        for c, o in zip(chunks, offsets)]}
        for c in chunks:
            texts.setdefault(hashlib.sha256(c.text.encode()).hexdigest(), c.text)
        docs.append(d)
    goals = {}
    for r in rows:
        if r["goal"]:
            goals[hashlib.sha256(r["goal"].encode()).hexdigest()] = r["goal"]
    by_project = {}
    for d in docs:
        p = by_project.setdefault(d["project"], {"docs": 0, "chunks": 0, "chars": 0, "exts": {}})
        p["docs"] += 1
        p["chunks"] += len(d["chunks"])
        p["chars"] += d["chars"]
        p["exts"][d["ext"]] = p["exts"].get(d["ext"], 0) + 1
    in_chars = sum(min(len(t), MAX_INPUT_CHARS) for t in texts.values()) + sum(len(g) for g in goals.values())
    print(json.dumps({"projects": by_project, "unique_chunks": len(texts), "goals": len(goals),
                      "input_chars": in_chars, "est_tokens_upper": in_chars // 2,
                      "est_cost_upper_usd": round(in_chars / 2 / 1e6 * PRICE_PER_MTOK, 5)}, indent=1))
    if mode != "run":
        return
    keys = list(texts) + list(goals)
    vecs, tokens, model = asyncio.run(embed_all(settings, [texts.get(k) or goals[k] for k in keys]))
    vec = dict(zip(keys, vecs))
    for d in docs:
        d["sims"] = {g: [round(cos(vec[c["sha"]], vec[g]), 5) for c in d["chunks"]] for g in goals}
    pos_goal = {r["project"]: hashlib.sha256((r["goal"] or "").encode()).hexdigest() for r in rows if r["goal"]}
    out = {"model": model, "tokens": tokens, "cost_usd": tokens / 1e6 * PRICE_PER_MTOK,
           "dims": len(vecs[0]), "goal_of_project": pos_goal, "docs": docs}
    with open("/tmp/spike_out.json", "w") as f:
        json.dump(out, f)
    print(json.dumps({"model": model, "tokens": tokens, "cost_usd": out["cost_usd"], "dims": out["dims"]}))


if __name__ == "__main__":
    PROJECTS.extend(sys.argv[2:])
    main(sys.argv[1] if len(sys.argv) > 1 else "dry")
