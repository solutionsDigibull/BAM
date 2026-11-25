"""Numbers for ADR 0046 from spike.py's output. Prints numbers and ids only (no text, no names).

    python analyse.py spike_out.json labels.json [HIGH_CUT MEDIUM_CUT]

labels.json (content labels, by the first 6 hex of a version's doc.md sha256):
    {"positive_projects": ["<project>", ...],   # every parsed doc of these is relevant to its goal
     "negative": ["ab12cd", ...],                # clearly another domain
     "adjacent": ["ef34ab", ...]}                # same domain, another company / purpose (reported apart)
A project's name is not a label: one test project held documents from three domains.
"""

import json
import sys
from statistics import mean

out = json.load(open(sys.argv[1], encoding="utf-8"))
labels = json.load(open(sys.argv[2], encoding="utf-8"))
HIGH_CUT = float(sys.argv[3]) if len(sys.argv) > 3 else 0.45
MEDIUM_CUT = float(sys.argv[4]) if len(sys.argv) > 4 else 0.40
docs = out["docs"]
goal_of = out["goal_of_project"]
by_md: dict[str, dict] = {}
for d in docs:
    by_md.setdefault(d["md"][:6], d)
LEVELS = ["HIGH", "MEDIUM", "LOW"]


def variants(sims: list[float]) -> dict[str, float]:
    s = sorted(sims, reverse=True)
    return {"top1": s[0], "top3": mean(s[:3]), "top5": mean(s[:5]), "mean_all": mean(s)}


def auc(pos: list[float], neg: list[float]) -> float:
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg))


def best_split(pos: list[float], neg: list[float]) -> tuple[float, float]:
    best = (0.0, 0.0)
    for t in sorted(set(pos + neg)):
        ba = (sum(p >= t for p in pos) / len(pos) + sum(n < t for n in neg) / len(neg)) / 2
        if ba > best[0]:
            best = (ba, t)
    return best


def level(x: float) -> str:
    return "HIGH" if x >= HIGH_CUT else "MEDIUM" if x >= MEDIUM_CUT else "LOW"


print(f"model {out['model']} dims {out['dims']} tokens {out['tokens']} cost ${out['cost_usd']:.5f}")
neg = [by_md[k] for k in labels["negative"]]
adj = [by_md[k] for k in labels["adjacent"]]

print("\n== 1. separation: relevant pack vs other domains, against the pack's own goal")
for proj in labels["positive_projects"]:
    g = goal_of[proj]
    pos = [d for d in docs if d["project"] == proj]
    print(f"  goal of {proj[:12]}..: {len(pos)} positives, {len(neg)} negatives")
    for v in ("top1", "top3", "top5", "mean_all"):
        P = [variants(d["sims"][g])[v] for d in pos]
        N = [variants(d["sims"][g])[v] for d in neg]
        A = [variants(d["sims"][g])[v] for d in adj]
        ba, t = best_split(P, N)
        print(f"    {v:8} AUC {auc(P, N):.3f}  best cut {t:.3f}  bal.acc {ba:.3f}  "
              f"pos {min(P):.3f}-{max(P):.3f} (mean {mean(P):.3f})  neg {min(N):.3f}-{max(N):.3f} "
              f"(mean {mean(N):.3f})  adjacent mean {mean(A):.3f}")

rows = [(d, variants(d["sims"][goal_of[d["project"]]])) for d in docs
        if d["llm"] and d["project"] in goal_of and d["llm"].get("goal_sha256") == goal_of[d["project"]]]
print(f"\n== 2. agreement with the stored LLM levels ({len(rows)} docs scored against their current goal)")
for v in ("top1", "top3", "top5", "mean_all"):
    hi = [f[v] for d, f in rows if d["llm"]["level"] == "HIGH"]
    rest = [f[v] for d, f in rows if d["llm"]["level"] != "HIGH"]
    lo = [f[v] for d, f in rows if d["llm"]["level"] == "LOW"]
    notlo = [f[v] for d, f in rows if d["llm"]["level"] != "LOW"]
    print(f"    {v:8} HIGH-vs-rest AUC {auc(hi, rest):.3f} | not-LOW-vs-LOW AUC {auc(notlo, lo):.3f}")

print(f"\n== 3. levels with top1, HIGH >= {HIGH_CUT}, MEDIUM >= {MEDIUM_CUT}")
m = {(a, b): 0 for a in LEVELS for b in LEVELS}
for d, f in rows:
    m[(d["llm"]["level"], level(f["top1"]))] += 1
print(f"    vs LLM: exact {sum(m[(a, a)] for a in LEVELS)}/{len(rows)}  (rows LLM, columns embedding H/M/L)")
for a in LEVELS:
    print(f"      LLM {a:6} " + " ".join(f"{m[(a, b)]:3}" for b in LEVELS))
for proj in labels["positive_projects"]:
    g = goal_of[proj]
    for name, group in (("negatives", neg), ("adjacent", adj)):
        c = {x: 0 for x in LEVELS}
        for d in group:
            c[level(variants(d["sims"][g])["top1"])] += 1
        print(f"    {name:9} vs goal of {proj[:12]}..: H {c['HIGH']} M {c['MEDIUM']} L {c['LOW']}")

print("\n== 4. text after the first 16,000 characters")
for proj in labels["positive_projects"]:
    g = goal_of[proj]
    long_ = [d for d in docs if d["project"] == proj and d["chars"] > 16000]
    changed = 0
    for d in long_:
        s = d["sims"][g]
        before = max(s[i] for i in range(len(s)) if d["chunks"][i]["off"] < 16000)
        changed += level(before) != level(max(s))
    print(f"    {proj[:12]}..: {len(long_)} docs longer than 16k; level changed by reading the rest: {changed}")

print("\n== 5. disagreements with the LLM (ids only)")
for d, f in rows:
    e = level(f["top1"])
    if e != d["llm"]["level"]:
        s = d["sims"][goal_of[d["project"]]]
        loc = d["chunks"][s.index(max(s))]["loc"]
        print(f"    {d['md'][:6]} goal {d['project'][:8]}.. {d['ext']} {d['chars']} chars "
              f"LLM {d['llm']['level']}/{d['llm']['score']} embedding {e} top1 {f['top1']:.3f} best in {loc}")
