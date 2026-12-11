#!/usr/bin/env python3
"""Bounded host-stress phases with CI job VMs, next to the live BAM / CubeSandbox / dev VMs (run as root, no job VM running).

  sudo ops/ci/host_stress.py --evidence DIR [--phases cpu,disk,membust] [--canaries 3]

cpu:     2 busy job VMs (8 vCPU) plus a low-priority burner (CPUWeight 20, Nice 19, 16 processes, own transient unit in sbam-ci.slice, 512 MiB cap) for 100 s: the host is
         driven past its 20 threads, at the lowest scheduling weight, so BAM, Keycloak and the Cube gateway must keep their latency; the CubeSandbox canary is run during it.
disk:    one job VM writing 12 GiB with fsync while a host-side 4 KiB write+fsync probe measures what a database on the data disk would feel (unlimited, then 150 MB/s).
membust: a stand-in for a developer-VM memory burst (a python process in its own unit, MemoryMax 7 GiB, touching 6 GiB for 60 s, outside the CI slice) while 2 job VMs touch
         3 GiB each: the host must not swap or drop below the floor, jobs must not be killed.
Abort (everything stopped): host MemAvailable < 12 GiB, swap +1 GiB, BAM API > 1 s three samples running (benchmark.Sampler), or any phase exceeding its cap.
Raw samples and per-phase summaries go to --evidence. Nothing here reads a secret or touches another tenant's cgroup.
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

BUSY = "python3 - <<'PY'\nimport multiprocessing as m,time\ndef f():\n    t=time.time()\n    while time.time()-t<__S__: pass\nps=[m.Process(target=f) for _ in range(4)]\n[p.start() for p in ps]\n[p.join() for p in ps]\nprint('BUSY-DONE')\nPY\n"
TOUCH = "python3 - <<'PY'\nimport time\nb=bytearray(__MB__*1024*1024)\nfor i in range(0,len(b),4096): b[i]=1\ntime.sleep(__S__)\nprint('TOUCH-DONE')\nPY\n"
WRITE = "python3 - <<'PY'\nimport os,time\nt=time.time();n=0\nf=open('/home/runner/w.bin','wb')\nwhile n<12288 and time.time()-t<150:\n    f.write(os.urandom(1<<20)*8);f.flush();os.fsync(f.fileno());n+=8\nprint('WROTE_MB',n,'SECS',round(time.time()-t,1))\nPY\n"
BURNER = "import multiprocessing as m,time\ndef f():\n    t=time.time()\n    while time.time()-t<100: pass\nps=[m.Process(target=f) for _ in range(16)]\n[p.start() for p in ps]\n[p.join() for p in ps]\n"
MEMBUST = "import time\nb=bytearray(6*1024**3)\nfor i in range(0,len(b),4096): b[i]=1\ntime.sleep(60)\n"
CANARY_UNIT = "cubesandbox-canary.service"
DATA = os.environ.get("CI_DATA_ROOT", "/srv/data/ci")


def vm(label: str, script: str, mem: int, cpus: int, timeout: int = 300) -> str:
    job = f"jhs{int(time.time()) % 100000}{abs(hash(label)) % 10000}{os.getpid() % 100}"
    B.vmctl("selftest", job, stdin=base64.b64encode(script.encode()).decode(), env={"CI_SELFTEST_TIMEOUT_S": str(timeout), "CI_VM_MEM_MB": str(mem), "CI_VM_CPUS": str(cpus), "CI_VM_DISK_GB": "30"})
    return job


def collect(jobs: list[str], ev: Path, tag: str, timeout: int = 320) -> list[dict[str, object]]:
    t0, out = time.time(), []
    while time.time() - t0 < timeout and any(j in B.vmctl("active").split() for j in jobs):
        time.sleep(3)
    for j in jobs:
        c = B.console(j)
        (ev / f"{tag}-{j}.console.txt").write_text(c)
        lines = [ln.strip() for ln in c.splitlines() if any(k in ln for k in ("DONE", "WROTE_MB", "Out of memory", "MemoryError"))]
        out.append({"job": j, "exit": "CI-SELFTEST-EXIT" in c, "lines": lines[:4], **B.unit_peak(j)})
        try:
            B.vmctl("stop", j)
        except RuntimeError:
            pass
    return out


def canary(n: int) -> list[float]:
    """Run the real CubeSandbox canary (creates a sandbox and checks egress) n times, one after another; seconds each."""
    res = []
    for _ in range(n):
        t = time.time()
        subprocess.run(["systemctl", "start", CANARY_UNIT], check=False, timeout=180)
        out = subprocess.run(["journalctl", "-u", CANARY_UNIT, "-n", "3", "--no-pager", "-o", "cat"], capture_output=True, text=True).stdout
        res.append(round(time.time() - t, 1))
        res.append(0.0) if "canary ok" not in out else None
    return res


def probe_fsync(n: int, gap: float = 0.5) -> list[float]:
    lat, p = [], Path(DATA) / "probe-hs.tmp"
    for _ in range(n):
        t = time.time()
        with open(p, "wb") as f:
            f.write(os.urandom(4096))
            f.flush()
            os.fsync(f.fileno())
        lat.append((time.time() - t) * 1000)
        time.sleep(gap)
    p.unlink(missing_ok=True)
    return lat


def main() -> int:  # noqa: C901
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--phases", default="cpu,disk,membust")
    ap.add_argument("--canaries", type=int, default=3)
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run as root")
    if B.vmctl("active").split():
        sys.exit("job VMs are running: refusing")
    ev = Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    aborted: list[str] = []
    units = ["sbam-ci-hs-burner.service", "sbam-ci-hs-membust.service"]

    def stop_all() -> None:
        for u in units:
            subprocess.run(["systemctl", "stop", u], check=False)
        for j in B.vmctl("active").split():
            B.vmctl("stop", j)

    def abort(why: str) -> None:
        aborted.append(why)
        print("ABORT:", why, flush=True)
        stop_all()

    sam = B.Sampler(ev / "samples.csv", 12000, abort)
    sam.start()
    sam.phase = "baseline"
    time.sleep(20)
    base_canary = canary(1)
    res: dict[str, object] = {"baseline_canary_s": base_canary}
    try:
        for ph in a.phases.split(","):
            if aborted:
                break
            sam.phase = ph
            print("phase", ph, flush=True)
            if ph == "cpu":
                jobs = [vm(f"cpu{i}", BUSY.replace("__S__", "100"), 4096, 4) for i in range(2)]
                time.sleep(15)
                subprocess.run(["systemd-run", "--quiet", "--collect", "--unit", "sbam-ci-hs-burner", "--slice", "sbam-ci.slice", "-p", "CPUWeight=20", "-p", "Nice=19", "-p", "MemoryMax=512M", "-p", "CPUQuota=1600%", "python3", "-c", BURNER], check=True)
                res["cpu_canary_s"] = canary(a.canaries)
                res["cpu_vms"] = collect(jobs, ev, "cpu", 200)
                subprocess.run(["systemctl", "stop", units[0]], check=False)
            elif ph == "disk":
                disk: list[dict[str, object]] = []
                for limit in ("none", "150M"):
                    if limit != "none":
                        subprocess.run(["systemctl", "set-property", "--runtime", "sbam-ci.slice", f"IOWriteBandwidthMax={DATA} {limit}"], check=True)
                    j = vm(f"disk-{limit}", WRITE, 2048, 2)
                    time.sleep(8)
                    lat = probe_fsync(24)
                    r = collect([j], ev, f"disk-{limit}", 240)
                    lat.sort()
                    disk.append({"limit": limit, "fsync_ms_p50": round(lat[len(lat) // 2], 2), "fsync_ms_p95": round(lat[int(len(lat) * 0.95) - 1], 2), "fsync_ms_max": round(lat[-1], 2), "vm": r})
                    subprocess.run(["systemctl", "revert", "sbam-ci.slice"], check=False)
                    time.sleep(10)
                res["disk"] = disk
            elif ph == "membust":
                jobs = [vm(f"mb{i}", TOUCH.replace("__MB__", "3072").replace("__S__", "70"), 4096, 2) for i in range(2)]
                time.sleep(20)
                subprocess.run(["systemd-run", "--quiet", "--collect", "--unit", "sbam-ci-hs-membust", "-p", "MemoryMax=7G", "-p", "MemorySwapMax=0", "-p", "OOMScoreAdjust=900", "python3", "-c", MEMBUST], check=True)
                res["membust_canary_s"] = canary(a.canaries)
                time.sleep(35)
                res["membust_vms"] = collect(jobs, ev, "membust", 200)
                subprocess.run(["systemctl", "stop", units[1]], check=False)
            time.sleep(20)
    finally:
        stop_all()
        subprocess.run(["systemctl", "revert", "sbam-ci.slice"], check=False)
        sam.stop_flag.set()
        sam.join(timeout=10)
        sam.write()
    res["aborted"] = aborted
    res["phases"] = B.summarise(sam.rows)
    (ev / "summary.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "phases"}, indent=1)[:3500])
    return 1 if aborted else 0


if __name__ == "__main__":
    sys.exit(main())
