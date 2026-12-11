#!/usr/bin/env python3
"""Summarise a swapwatch log (read-only). Usage: swapwatch-report.py LOG [--md]. Answers: how many swap-out events, how large, were any CI VMs running,
which processes held the swapped pages, how loaded the page cache and memory pressure were."""
import re
import sys
from collections import Counter

path = sys.argv[1]
text = open(path, errors="replace").read()
events = [e for e in re.split(r"^=== ", text, flags=re.M) if e.strip()]
rows = []
for e in events:
    m = re.match(r"(\S+) swapout=(\d+)MiB swapin=(\d+)MiB", e)
    if not m:
        continue
    vm = re.search(r"-- qemu units: (\d+) CI VMs; (\d+) qemu total", e)
    psi = re.search(r"avg10=([\d.]+)", e)
    cached = re.search(r"Cached:\s+(\d+) kB", e)
    top = re.findall(r"^(\d+) MiB (\S+) pid=(\d+)", e, flags=re.M)
    rows.append(
        {
            "t": m.group(1),
            "out": int(m.group(2)),
            "in": int(m.group(3)),
            "ci_vms": int(vm.group(1)) if vm else -1,
            "psi": float(psi.group(1)) if psi else -1.0,
            "cached_gib": round(int(cached.group(1)) / 1048576, 1) if cached else -1,
            "top": [(n, int(mb)) for mb, n, _ in top],
        }
    )
procs = Counter()
for r in rows:
    for n, mb in r["top"]:
        procs[n] = max(procs[n], mb)
with_ci = [r for r in rows if r["ci_vms"] > 0]
print(f"events: {len(rows)}; total swap-out {sum(r['out'] for r in rows)} MiB; largest {max((r['out'] for r in rows), default=0)} MiB; total swap-in {sum(r['in'] for r in rows)} MiB")
print(f"events with at least one CI VM running: {len(with_ci)} of {len(rows)}")
if rows:
    print(f"window: {rows[0]['t']} .. {rows[-1]['t']}; max memory PSI some avg10 at an event: {max(r['psi'] for r in rows)}%; page cache at events: {min(r['cached_gib'] for r in rows)}-{max(r['cached_gib'] for r in rows)} GiB")
print("largest VmSwap holders seen (MiB, max per process name): " + ", ".join(f"{n} {mb}" for n, mb in procs.most_common(6)))
for r in rows:
    print(f"  {r['t']} out={r['out']} in={r['in']} ci_vms={r['ci_vms']} psi={r['psi']} cache={r['cached_gib']}GiB")
