#!/usr/bin/env python3
"""Collect every profiles*.jsonl under an evidence directory into one markdown table (workload x guest size): outcome, wall time, guest peak, PSI."""

import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
rows = []
for f in sorted(root.rglob("profiles*.jsonl")):
    for line in f.read_text().splitlines():
        r = json.loads(line)
        r["_src"] = str(f.parent.relative_to(root))
        rows.append(r)
rows.sort(key=lambda r: (r["workload"], r["vm_mem_mb"], r["_src"]))
print("| workload | guest MiB | vCPU | outcome | guest wall s | peak used MiB | peak anon MiB | mem stall s (some/full) | io stall s | longest phase | run |")
print("|---|---|---|---|---|---|---|---|---|---|---|")
for r in rows:
    ph = r.get("phases", {})
    longest = max(ph.items(), key=lambda kv: kv[1]["secs"], default=("", {"secs": 0}))
    print(
        f"| {r['workload']} | {r['vm_mem_mb']} | {r.get('vm_cpus', '')} | {r['outcome']} | {r.get('guest_wall_s', '')} | {r.get('guest_peak_used_mb', '')} | "
        f"{r.get('guest_peak_anon_mb', '')} | {r.get('psi_mem_some_s', '')} / {r.get('psi_mem_full_s', '')} | {r.get('psi_io_some_s', '')} | "
        f"{longest[0]} {longest[1]['secs']} | {r['_src']} |"
    )

# ---- repeats: per (workload, guest MiB, vCPU) over every run that passed: n, wall mean/min/max/CV, peak used max, stall max
import statistics  # noqa: E402

print("\n\n| workload | guest MiB | vCPU | passed/runs | wall s mean (min-max) | CV % | peak used MiB max | mem stall s max | io stall s max |")
print("|---|---|---|---|---|---|---|---|---|")
groups: dict[tuple[str, int, object], list[dict]] = {}
for r in rows:
    groups.setdefault((r["workload"], r["vm_mem_mb"], r.get("vm_cpus", "")), []).append(r)
for (w, m, c), rs in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], str(kv[0][2]))):
    ok = [r for r in rs if r["outcome"] == "pass" and r.get("guest_wall_s")]
    if len(rs) < 2:
        continue
    walls = [r["guest_wall_s"] for r in ok]
    cv = (statistics.pstdev(walls) / statistics.mean(walls) * 100) if len(walls) > 1 else 0.0
    print(
        f"| {w} | {m} | {c} | {len(ok)}/{len(rs)} | {statistics.mean(walls) if walls else float('nan'):.0f} ({min(walls, default=0):.0f}-{max(walls, default=0):.0f}) | {cv:.1f} | "
        f"{max((r.get('guest_peak_used_mb') or 0) for r in rs)} | {max((r.get('psi_mem_some_s') or 0) for r in rs)} | {max((r.get('psi_io_some_s') or 0) for r in rs)} |"
    )
