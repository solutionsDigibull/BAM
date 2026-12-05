#!/usr/bin/env python3
"""Bounded kernel-control experiments on the CI slice (run as root, ONLY when no job VM is running). Each experiment has an abort guard (host MemAvailable,
swap growth, BAM latency) and restores the slice settings afterwards. Nothing here touches another tenant's cgroup.

  sudo ops/ci/cgroup_experiments.py --evidence DIR io|memhigh

io:      a disk-writing VM (3 GiB fsync writes x3) with and without `IOWriteBandwidthMax` on the slice: measured write rate of the slice and the host
         disk utilisation, plus a latency probe (fsync of a small file on the data disk) to see whether the limit protects other tenants.
memhigh: two VMs each touching more than half of the slice (the admission-bypassed incident, but sized to stay inside the VM limits) with
         `MemoryHigh` set on the slice: does the kernel throttle (PSI) instead of killing, and what is left of the jobs?
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark as B  # noqa: E402

SLICE = "sbam-ci.slice"
DATA = os.environ.get("CI_DATA_ROOT", "/srv/data/ci")

WRITER = """
python3 - <<'PY'
import os, time
t=time.time(); n=0
with open('/home/runner/w.bin','wb') as f:
    while time.time()-t < 40 and n < 6144:
        f.write(os.urandom(1<<20)*8); f.flush(); os.fsync(f.fileno()); n+=8
print('WROTE_MB', n, 'SECS', round(time.time()-t,1))
PY
"""

TOUCH = """
python3 - <<'PY'
import time
b=bytearray(__MB__*1024*1024)
for i in range(0,len(b),4096): b[i]=1
time.sleep(25)
print('TOUCHED __MB__')
PY
"""


def setprop(*props: str) -> None:
    subprocess.run(["systemctl", "set-property", "--runtime", SLICE, *props], check=True)


def fsync_probe(n: int = 20) -> float:
    """Median ms of write+fsync of 4 KiB on the data disk (what a database on that disk would feel)."""
    lat = []
    p = Path(DATA) / "probe.tmp"
    for _ in range(n):
        t = time.time()
        with open(p, "wb") as f:
            f.write(os.urandom(4096))
            f.flush()
            os.fsync(f.fileno())
        lat.append((time.time() - t) * 1000)
        time.sleep(0.5)
    p.unlink(missing_ok=True)
    lat.sort()
    return round(lat[len(lat) // 2], 2)


def run_vm(label: str, script: str, mem: int, cpus: int, ev: Path, timeout: int = 240) -> dict[str, object]:
    job = f"jexp{int(time.time()) % 100000}{abs(hash(label)) % 10000}{os.getpid() % 100}"
    t0 = time.time()
    B.vmctl("selftest", job, stdin=base64.b64encode(script.encode()).decode(), env={"CI_SELFTEST_TIMEOUT_S": str(timeout), "CI_VM_MEM_MB": str(mem), "CI_VM_CPUS": str(cpus), "CI_VM_DISK_GB": "30"})
    return {"job": job, "t0": t0, "label": label}


def finish(v: dict[str, object], ev: Path, timeout: int = 240) -> dict[str, object]:
    job = str(v["job"])
    while time.time() - float(v["t0"]) < timeout + 20:
        c = B.console(job)
        if "CI-SELFTEST-EXIT" in c or job not in B.vmctl("active").split():
            break
        time.sleep(2)
    c = B.console(job)
    (ev / f"{v['label']}.console.txt").write_text(c)
    peak = B.unit_peak(job)
    try:
        B.vmctl("stop", job)
    except RuntimeError:
        pass
    lines = [ln.strip() for ln in c.splitlines() if "WROTE_MB" in ln or "TOUCHED" in ln or "Out of memory" in ln or "MemoryError" in ln or "Killed" in ln]
    return {"label": v["label"], "wall_s": round(time.time() - float(v["t0"]), 1), "lines": lines[:6], "exit": "CI-SELFTEST-EXIT" in c, **peak}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", required=True)
    ap.add_argument("which", choices=["io", "memhigh"])
    ap.add_argument("--io-limit", default="150M")
    ap.add_argument("--mem-high", default="7G")
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run as root")
    if B.vmctl("active").split():
        sys.exit("job VMs are running: refusing")
    ev = Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    aborted: list[str] = []

    def abort(why: str) -> None:
        aborted.append(why)
        print("ABORT:", why, flush=True)
        for j in B.vmctl("active").split():
            B.vmctl("stop", j)

    sam = B.Sampler(ev / "samples.csv", 12000, abort)
    sam.start()
    sam.phase = "baseline"
    time.sleep(10)
    out: dict[str, object] = {"experiment": a.which, "runs": []}
    runs: list[dict[str, object]] = out["runs"]  # type: ignore[assignment]
    try:
        if a.which == "io":
            for limit in ("none", a.io_limit):
                sam.phase = f"io_{limit}"
                if limit != "none":
                    setprop(f"IOWriteBandwidthMax={DATA} {limit}")
                v = run_vm(f"io-{limit}", WRITER, 2048, 2, ev)
                time.sleep(12)
                probe = fsync_probe()
                r = finish(v, ev)
                r.update(limit=limit, host_fsync_probe_ms_median=probe)
                runs.append(r)
                subprocess.run(["systemctl", "revert", SLICE], check=False)
                time.sleep(10)
        else:
            for high in ("none", a.mem_high):
                sam.phase = f"memhigh_{high}"
                if high != "none":
                    setprop(f"MemoryHigh={high}")
                vs = [run_vm(f"mh-{high}-{i}", TOUCH.replace("__MB__", "4600"), 6144, 2, ev, 300) for i in range(2)]
                res = [finish(v, ev, 300) for v in vs]
                for r in res:
                    r["memory_high"] = high
                runs += res
                subprocess.run(["systemctl", "revert", SLICE], check=False)
                time.sleep(10)
    finally:
        # `set-property X=` leaves an explicit "infinity" override that shadows the unit file; revert removes the runtime overrides this script made
        subprocess.run(["systemctl", "revert", SLICE], check=False)
        sam.stop_flag.set()
        sam.join(timeout=10)
        sam.write()
        for j in B.vmctl("active").split():
            B.vmctl("stop", j)
    out["aborted"] = aborted
    out["phases"] = B.summarise(sam.rows)
    (ev / "summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({"runs": runs, "aborted": aborted}, indent=1)[:3000])
    return 1 if aborted else 0


if __name__ == "__main__":
    sys.exit(main())
