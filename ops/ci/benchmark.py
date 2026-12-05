#!/usr/bin/env python3
"""Controlled resource and latency benchmark of the shared CI service next to the live BAM and CubeSandbox workloads (run as root).

  sudo ops/ci/benchmark.py --evidence DIR [--baseline-s 90] [--plan 1x8192:3,2x4096:1] [--abort-mem-mb 12000]

Phases: baseline (no CI) -> 1 job VM running a realistic workload -> 2 concurrent job VMs ... up to --max-vms. Every phase samples every
2 s: host CPU busy %, load1, MemAvailable, swap used, the data disk's utilisation and throughput, the sbam-ci.slice cgroup (CPU, memory,
OOM kills) and the latency of services that must not suffer: BAM API, Keycloak, the CubeSandbox gateway and a Postgres SELECT 1. The job
VMs run through the same ci-vmctl, slice, user and egress filter as real jobs (selftest mode). The run STOPS ITSELF (VMs stopped) when host
available memory falls below --abort-mem-mb, swap grows by more than 1 GiB, or BAM latency stays above 1 s for three samples.
Raw samples (CSV), per-VM timings and a summary (JSON + markdown) go to --evidence. Nothing here reads a secret.
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VMCTL = os.environ.get("CI_VMCTL", str(HERE / "ci-vmctl"))
DATA = os.environ.get("CI_DATA_ROOT", "/srv/data/ci")
def _slice_path() -> Path:
    """cgroup directory of sbam-ci.slice (systemd nests it under the implicit parent sbam.slice: /sbam.slice/sbam-ci.slice)."""
    r = subprocess.run(["systemctl", "show", "sbam-ci.slice", "-p", "ControlGroup", "--value"], capture_output=True, text=True, check=False)
    return Path("/sys/fs/cgroup" + (r.stdout.strip() or "/sbam-ci.slice"))


SLICE = _slice_path()
SERVICES = {
    "bam_api": "http://127.0.0.1:8000/api/v1/projects",  # 401 without a token: the whole FastAPI stack answered
    "keycloak": "http://127.0.0.1:8080/realms/master",  # 200, database backed
}
if os.environ.get("BENCH_CUBE_GW_URL"):  # the CubeSandbox gateway health URL of the host under test (401 without a token = the process answered)
    SERVICES["cube_gw"] = os.environ["BENCH_CUBE_GW_URL"]
GUEST_WORKLOAD = r"""
t() { date +%s.%N; }
echo "WL start $(t)"
python3 - <<'PY' &
import hashlib, time
end = time.time() + 75
n = 0
while time.time() < end:
    hashlib.sha256(b"x" * 4096).digest(); n += 1
print("WL cpu_loops", n)
PY
for i in 1 2 3; do python3 -c "
import hashlib, time
e = time.time() + 75
while time.time() < e: hashlib.sha256(b'x' * 4096).digest()
" & done
python3 -c "
b = bytearray(__MEM_GIB__ * 1024**3); b[::4096] = b'x' * len(b[::4096]); import time; time.sleep(30); print('WL mem touched')
" &
echo "WL disk_write_begin $(t)"
dd if=/dev/zero of=/home/runner/big bs=1M count=__DD_MB__ conv=fsync 2>&1 | tail -1
echo "WL disk_write_end $(t)"
dd if=/home/runner/big of=/dev/null bs=1M iflag=direct 2>&1 | tail -1
echo "WL disk_read_end $(t)"
mkdir -p /home/runner/b && cd /home/runner/b
printf 'FROM busybox:1.37.0\nRUN dd if=/dev/urandom of=/blob bs=1M count=400\nRUN sha256sum /blob > /sum\n' > Dockerfile
docker build -q -t bench:1 . >/dev/null 2>&1 && echo "WL docker_build_ok $(t)" || echo "WL docker_build_FAILED $(t)"
docker run --rm bench:1 cat /sum >/dev/null 2>&1 && echo "WL docker_run_ok $(t)"
wait
echo "WL end $(t)"
"""


def now() -> float:
    return time.time()


def cpu_times() -> tuple[float, float]:
    f = open("/proc/stat").readline().split()[1:]
    vals = list(map(int, f))
    idle = vals[3] + vals[4]
    return sum(vals), idle


def meminfo() -> dict[str, int]:
    out = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":")
        out[k] = int(v.split()[0]) // 1024
    return out


def disk_dev() -> str:
    st = os.stat(DATA)
    p = os.path.realpath(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}")
    return os.path.basename(p)


def disk_stat(dev: str) -> tuple[int, int, int]:
    for line in open("/proc/diskstats"):
        p = line.split()
        if p[2] == dev:
            return int(p[5]), int(p[9]), int(p[12])  # sectors read, sectors written, ms doing I/O
    return 0, 0, 0


def http_ms(url: str) -> float:
    t = time.perf_counter()
    try:
        urllib.request.urlopen(url, timeout=5).read()  # noqa: S310
    except urllib.error.HTTPError:
        pass  # 401 and the like: the service answered
    except Exception:  # noqa: BLE001
        return -1.0
    return (time.perf_counter() - t) * 1000


def pg_ms() -> float:
    t = time.perf_counter()
    r = subprocess.run(
        ["docker", "exec", "sbam-postgres-1", "pg_isready", "-q"], capture_output=True, timeout=10, check=False
    )
    return (time.perf_counter() - t) * 1000 if r.returncode == 0 else -1.0


def slice_stats() -> dict[str, float]:
    out: dict[str, float] = {"slice_cpu_usec": 0, "slice_mem_mb": 0, "slice_oom_kill": 0, "slice_pids": 0}
    try:
        for line in (SLICE / "cpu.stat").read_text().splitlines():
            if line.startswith("usage_usec"):
                out["slice_cpu_usec"] = int(line.split()[1])
        out["slice_mem_mb"] = int((SLICE / "memory.current").read_text()) // 2**20
        for line in (SLICE / "memory.events").read_text().splitlines():
            if line.startswith("oom_kill"):
                out["slice_oom_kill"] = int(line.split()[1])
        out["slice_pids"] = int((SLICE / "pids.current").read_text())
    except OSError:
        pass
    return out


class Sampler(threading.Thread):
    def __init__(self, path: Path, abort_mem_mb: int, on_abort) -> None:  # type: ignore[no-untyped-def]
        super().__init__(daemon=True)
        self.path, self.abort_mem_mb, self.on_abort = path, abort_mem_mb, on_abort
        self.phase = "idle"
        self.stop_flag = threading.Event()
        self.rows: list[dict[str, float | str]] = []
        self.dev = disk_dev()
        self.swap0 = meminfo()["SwapTotal"] - meminfo()["SwapFree"]
        self.slow = 0

    def run(self) -> None:
        prev_cpu, prev_disk, prev_t = cpu_times(), disk_stat(self.dev), now()
        prev_slice = slice_stats()
        n = 0
        while not self.stop_flag.is_set():
            time.sleep(2)
            n += 1
            cpu, disk, t = cpu_times(), disk_stat(self.dev), now()
            m = meminfo()
            dt = t - prev_t
            busy = 100 * (1 - (cpu[1] - prev_cpu[1]) / max(1, cpu[0] - prev_cpu[0]))
            sl = slice_stats()
            row: dict[str, float | str] = {
                "t": round(t, 1),
                "phase": self.phase,
                "cpu_busy_pct": round(busy, 1),
                "load1": os.getloadavg()[0],
                "mem_avail_mb": m["MemAvailable"],
                "swap_used_mb": m["SwapTotal"] - m["SwapFree"],
                "disk_util_pct": round(100 * (disk[2] - prev_disk[2]) / (dt * 1000), 1),
                "disk_read_mbs": round((disk[0] - prev_disk[0]) * 512 / 2**20 / dt, 1),
                "disk_write_mbs": round((disk[1] - prev_disk[1]) * 512 / 2**20 / dt, 1),
                "slice_cpu_cores": round((sl["slice_cpu_usec"] - prev_slice["slice_cpu_usec"]) / 1e6 / dt, 2),
                "slice_mem_mb": sl["slice_mem_mb"],
                "slice_oom_kill": sl["slice_oom_kill"],
                "slice_pids": sl["slice_pids"],
            }
            for name, url in SERVICES.items():
                row[f"{name}_ms"] = round(http_ms(url), 2)
            if n % 3 == 0:
                row["postgres_ms"] = round(pg_ms(), 1)
            self.rows.append(row)
            prev_cpu, prev_disk, prev_t, prev_slice = cpu, disk, t, sl
            self.slow = self.slow + 1 if float(row["bam_api_ms"]) > 1000 else 0
            why = None
            if m["MemAvailable"] < self.abort_mem_mb:
                why = f"host MemAvailable {m['MemAvailable']} MiB < {self.abort_mem_mb}"
            elif row["swap_used_mb"] - self.swap0 > 1024:  # type: ignore[operator]
                why = "swap grew by more than 1 GiB"
            elif self.slow >= 3:
                why = "BAM API latency > 1 s for three samples"
            if why:
                self.on_abort(why)
                return

    def write(self) -> None:
        keys: list[str] = []
        for r in self.rows:
            for k in r:
                if k not in keys:
                    keys.append(k)
        with open(self.path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(self.rows)


def vmctl(*args: str, stdin: str | None = None, env: dict[str, str] | None = None) -> str:
    # bytes in, bytes out: a serial console carries partial multi-byte sequences, which must not crash the run (it did once)
    r = subprocess.run(
        [VMCTL, *args], input=stdin.encode() if stdin is not None else None, capture_output=True, timeout=180, check=False, env={**os.environ, **(env or {})}
    )
    if r.returncode:
        raise RuntimeError(f"ci-vmctl {args[0]}: {r.stderr.decode(errors='replace').strip()[:300]}")
    return r.stdout.decode(errors="replace")


def console(job: str) -> str:
    try:
        return vmctl("console", job).replace("\r", "")
    except RuntimeError:
        return ""


def unit_peak(job: str) -> dict[str, object]:
    """What systemd recorded for the VM's unit: memory peak, CPU time, and whether the kernel OOM-killed it."""
    out = subprocess.run(["journalctl", "-u", f"sbam-ci-vm-{job}.service", "-o", "cat", "--no-pager"], capture_output=True, check=False).stdout.decode(errors="replace")
    peak = [ln for ln in out.splitlines() if "memory peak" in ln or "oom" in ln.lower() or "Failed" in ln]
    return {"unit_journal": peak}


def run_vms(n: int, ev: Path, label: str, timeout_s: int = 420, vm_mem_mb: int = 8192, wl_mem_gib: int = 3, dd_mb: int = 3072) -> list[dict[str, object]]:
    payload = base64.b64encode(GUEST_WORKLOAD.replace("__MEM_GIB__", str(wl_mem_gib)).replace("__DD_MB__", str(dd_mb)).encode()).decode()
    jobs = [f"jbench{int(now())}{i}{os.getpid() % 1000}" for i in range(n)]
    t0 = {}
    for j in jobs:
        t0[j] = now()
        vmctl("selftest", j, stdin=payload, env={"CI_SELFTEST_TIMEOUT_S": str(timeout_s), "CI_VM_MEM_MB": str(vm_mem_mb)})
    res: dict[str, dict[str, object]] = {j: {"vm": j, "label": label} for j in jobs}
    deadline = now() + timeout_s
    while now() < deadline:
        alive = set(vmctl("active").split())
        for j in jobs:
            c = console(j)
            r = res[j]
            if "CI-SELFTEST-BEGIN" in c and "job_start_s" not in r:
                r["job_start_s"] = round(now() - t0[j], 1)
            if "CI-SELFTEST-EXIT" in c and "job_end_s" not in r:
                r["job_end_s"] = round(now() - t0[j], 1)
        if not (alive & set(jobs)):
            break
        time.sleep(1)
    for j in jobs:
        c = console(j)
        (ev / f"{label}-{j}.console.txt").write_text(c)
        r = res[j]
        r["workload_lines"] = [ln.strip() for ln in c.splitlines() if ln.strip().startswith("WL ") or "bytes" in ln and "copied" in ln]
        r["exit"] = next((ln.split("CI-SELFTEST-EXIT")[1].strip() for ln in c.splitlines() if "CI-SELFTEST-EXIT" in ln), "none")
        r["vm_mem_mb"] = vm_mem_mb
        r.update(unit_peak(j))
        vmctl("stop", j)
    return list(res.values())


def pct(vals: list[float], p: float) -> float:
    vals = sorted(vals)
    return vals[min(len(vals) - 1, int(round((len(vals) - 1) * p)))] if vals else float("nan")


def summarise(rows: list[dict[str, float | str]]) -> dict[str, dict[str, dict[str, float]]]:
    out: dict[str, dict[str, dict[str, float]]] = {}
    for phase in dict.fromkeys(str(r["phase"]) for r in rows):
        rs = [r for r in rows if r["phase"] == phase]
        out[phase] = {"samples": {"n": float(len(rs))}}
        for k in rs[0]:
            if k in ("t", "phase"):
                continue
            vals = [float(r[k]) for r in rs if k in r and r[k] != "" and float(r[k]) >= 0]
            if vals:
                out[phase][k] = {
                    "min": min(vals),
                    "p50": statistics.median(vals),
                    "p95": pct(vals, 0.95),
                    "max": max(vals),
                    "mean": round(statistics.fmean(vals), 2),
                }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--baseline-s", type=int, default=90)
    ap.add_argument("--plan", default="1x8192:3,2x4096:1", help="phases as COUNTxVM_MEM_MB:WORKLOAD_MEM_GIB, comma separated")
    ap.add_argument("--abort-mem-mb", type=int, default=12000)
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run as root")
    ev = Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    aborted: list[str] = []

    def abort(why: str) -> None:
        aborted.append(why)
        print(f"ABORT: {why}", flush=True)
        for j in vmctl("active").split():
            vmctl("stop", j)

    s = Sampler(ev / "samples.csv", a.abort_mem_mb, abort)
    s.start()
    vm_results: list[dict[str, object]] = []
    s.phase = "baseline"
    print(f"baseline {a.baseline_s}s ...", flush=True)
    time.sleep(a.baseline_s)
    for step in a.plan.split(","):
        if aborted:
            break
        spec, wl = step.split(":")
        n, mem = (int(x) for x in spec.split("x"))
        s.phase = f"ci_{n}x{mem}MiB"
        print(f"phase: {n} concurrent job VM(s) of {mem} MiB ...", flush=True)
        vm_results += run_vms(n, ev, s.phase, vm_mem_mb=mem, wl_mem_gib=int(wl), dd_mb=min(3072, int(wl) * 1024))
        s.phase = f"cooldown_after_{n}x{mem}"
        time.sleep(20)
    s.stop_flag.set()
    s.join(timeout=10)
    s.write()
    summary = {
        "host": {"mem_total_mb": meminfo()["MemTotal"], "cpus": os.cpu_count(), "data_disk": s.dev},
        "aborted": aborted,
        "vms": vm_results,
        "phases": summarise(s.rows),
    }
    (ev / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({"aborted": aborted, "phases": list(summary["phases"])}, indent=1))
    return 1 if aborted else 0


if __name__ == "__main__":
    raise SystemExit(main())
