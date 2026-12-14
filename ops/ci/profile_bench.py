#!/usr/bin/env python3
"""Per-workload memory/CPU/time profiling of the real BAM CI jobs inside production-path job VMs (run as root).

  sudo ops/ci/profile_bench.py --evidence DIR --workload unit --mem 8192 [--cpus 4] [--disk 30] [--timeout 2400]

One VM per run through `ci-vmctl selftest` (same user, slice, egress filter as a real job). The guest script (ops/ci/workloads/_common.sh +
<workload>.sh) streams "@@" lines to the serial console: phases with exit code and seconds, a 5 s guest sampler (MemAvailable, anon, PSI), disk
use, guest OOM count. The host side samples with benchmark.Sampler (host + slice + service latency) and stops the VM if the abort guard trips.
Outcome per run: pass / fail (a phase failed) / oom (VM unit killed, console stops) / timeout. Raw console + samples go to --evidence.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import itertools
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark as B

_SEQ = itertools.count()
WL = Path(__file__).resolve().parent / "workloads"


def parse(console: str) -> dict[str, object]:
    phases: dict[str, dict[str, float]] = {}
    samples: list[list[float]] = []
    out: dict[str, object] = {"phases": phases}
    begin = end = None
    for ln in console.splitlines():
        i = ln.find("@@")
        if i < 0:
            continue
        f = ln[i + 2 :].split()
        if not f:
            continue
        try:
            if f[0] == "BEGIN":
                begin = float(f[1])
                out["guest_mem_total_mb"] = int(re.search(r"mem_total_kb=(\d+)", ln).group(1)) // 1024  # type: ignore[union-attr]
            elif f[0] == "END":
                end = float(f[1])
            elif f[0] == "PHASE":
                phases[f[1]] = {
                    "rc": int(f[2].split("=")[1]),
                    "secs": float(f[3].split("=")[1]),
                }
            elif f[0] == "S" and len(f) >= 9:
                samples.append([float(x) for x in f[1:9]])
            elif f[0] in ("DISK_USED_MB", "GUEST_OOM_KILLS", "IMAGE_MB"):
                out[f[0].lower()] = int(f[1])
            elif f[0] == "CONTAINERS":
                out.setdefault("containers", []).append(ln[i + 2 :].strip())  # type: ignore[union-attr]
            elif f[0] == "T":
                out.setdefault("tail", []).append(" ".join(f[1:]))  # type: ignore[union-attr]
        except (ValueError, IndexError, AttributeError):
            continue
    if samples:
        t0 = samples[0][0]
        total = out.get("guest_mem_total_mb", 0)
        out["guest_min_avail_mb"] = round(min(s[1] for s in samples) / 1024)
        out["guest_peak_used_mb"] = round(total - min(s[1] for s in samples) / 1024) if total else None  # type: ignore[operator]
        out["guest_peak_anon_mb"] = round(max(s[2] for s in samples) / 1024)
        last, first = samples[-1], samples[0]
        out["psi_mem_some_s"] = round((last[3] - first[3]) / 1e6, 2)
        out["psi_mem_full_s"] = round((last[4] - first[4]) / 1e6, 2)
        out["psi_io_some_s"] = round((last[5] - first[5]) / 1e6, 2)
        out["psi_cpu_some_s"] = round((last[6] - first[6]) / 1e6, 2)
        out["guest_swap_max_mb"] = round(max(s[7] for s in samples) / 1024)
        out["samples"] = len(samples)
        out["sample_span_s"] = round(samples[-1][0] - t0, 1)
    if begin and end:
        out["guest_wall_s"] = round(end - begin, 1)
    return out


def run_one(
    name: str,
    mem: int,
    cpus: int,
    disk: int,
    timeout: int,
    ev: Path,
    sampler: B.Sampler,
    tag: str = "",
) -> dict[str, object]:
    script = (
        (WL / "_common.sh").read_text() + "\n" + (WL / f"{name}.sh").read_text() + "\n"
    )
    payload = base64.b64encode(script.encode()).decode()
    job = f"jprof{int(time.time()) % 100000}{os.getpid() % 100}{next(_SEQ)}"
    label = f"{name}_{mem}MiB" + (f"_{tag}" if tag else "")
    if not tag:
        sampler.phase = label
    t0 = time.time()
    B.vmctl(
        "selftest",
        job,
        stdin=payload,
        env={
            "CI_SELFTEST_TIMEOUT_S": str(timeout),
            "CI_VM_MEM_MB": str(mem),
            "CI_VM_CPUS": str(cpus),
            "CI_VM_DISK_GB": str(disk), "CI_VM_BALLOON": os.environ.get("PROFILE_BALLOON", "0"),
            **({"CI_GOLDEN_CANDIDATE": os.environ["PROFILE_GOLDEN"]} if os.environ.get("PROFILE_GOLDEN") else {}),
        },
    )
    outcome, c = "timeout", ""
    while time.time() - t0 < timeout + 30:
        time.sleep(3)
        c = B.console(job)
        if "CI-SELFTEST-EXIT" in c:
            outcome = "finished"
            break
        if job not in B.vmctl("active").split():
            outcome = "vm_gone"
            c = B.console(job)
            break
        if sampler.stop_flag.is_set():
            outcome = "aborted"
            break
    c = B.console(job) or c
    (ev / f"{label}.console.txt").write_text(c)
    peak = B.unit_peak(job)
    try:
        B.vmctl("stop", job)
    except RuntimeError:
        pass
    r = parse(c)
    r.update(
        workload=name,
        vm_mem_mb=mem,
        vm_cpus=cpus,
        host_wall_s=round(time.time() - t0, 1),
        **peak,
    )
    journal = " ".join(peak["unit_journal"])  # type: ignore[arg-type]
    failed = [p for p, v in r["phases"].items() if v["rc"] != 0]  # type: ignore[union-attr]
    # the qemu command line in the journal contains "deflate-on-oom": match only what the kernel/systemd say about a kill
    oom = bool(re.search(r"oom-kill|out of memory|invoked oom-killer", journal, re.I)) or r.get("guest_oom_kills", 0) not in (0, None)
    if outcome == "finished":
        outcome = "fail" if failed else "pass"
    if oom:
        outcome = "oom"
    r["outcome"], r["failed_phases"] = outcome, failed
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--workload", required=True, nargs="+")
    ap.add_argument("--mem", type=int, nargs="+", default=[8192])
    ap.add_argument("--cpus", type=int, default=4)
    ap.add_argument("--disk", type=int, default=30)
    ap.add_argument("--timeout", type=int, default=2400)
    ap.add_argument("--abort-mem-mb", type=int, default=12000)
    ap.add_argument(
        "--parallel",
        default="",
        help="WORKLOAD:MEM_MB[:CPUS],... started CONCURRENTLY (one concurrency-matrix cell); use --workload - with it",
    )
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run as root")
    ev = Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    a.workload = [w for w in a.workload if w != "-"]
    if B.vmctl("active").split():
        sys.exit("job VMs already running: refusing to start (one at a time)")
    aborted: list[str] = []

    def abort(why: str) -> None:
        aborted.append(why)
        print(f"ABORT: {why}", flush=True)
        for j in B.vmctl("active").split():
            B.vmctl("stop", j)

    s = B.Sampler(ev / "samples.csv", a.abort_mem_mb, abort)
    s.start()
    s.phase = "baseline"
    time.sleep(10)
    results = []
    if a.parallel:
        specs = [x.split(":") for x in a.parallel.split(",")]
        s.phase = "parallel_" + "+".join(f"{w}{m}" for w, m, *_ in specs)
        out: list[dict[str, object]] = []

        def one(i: int, sp: list[str]) -> None:
            cpus = int(sp[2]) if len(sp) > 2 else a.cpus
            out.append(run_one(sp[0], int(sp[1]), cpus, a.disk, a.timeout, ev, s, tag=f"p{i}"))

        ths = [threading.Thread(target=one, args=(i, sp)) for i, sp in enumerate(specs)]
        for t in ths:
            t.start()
            time.sleep(2)
        for t in ths:
            t.join()
        for r in out:
            results.append(r)
            (ev / "profiles.jsonl").open("a").write(json.dumps(r) + "\n")
            print(
                json.dumps(
                    {
                        k: r.get(k)
                        for k in ("workload", "vm_mem_mb", "outcome", "guest_wall_s", "guest_peak_used_mb", "failed_phases")
                    }
                ),
                flush=True,
            )
    for w in a.workload:
        for m in a.mem:
            if aborted:
                break
            print(f"== {w} @ {m} MiB", flush=True)
            r = run_one(w, m, a.cpus, a.disk, a.timeout, ev, s)
            results.append(r)
            print(
                json.dumps(
                    {
                        k: r.get(k)
                        for k in (
                            "workload",
                            "vm_mem_mb",
                            "outcome",
                            "guest_wall_s",
                            "guest_peak_used_mb",
                            "guest_peak_anon_mb",
                            "psi_mem_some_s",
                            "failed_phases",
                        )
                    }
                ),
                flush=True,
            )
            (ev / "profiles.jsonl").open("a").write(json.dumps(r) + "\n")
            s.phase = "cooldown"
            time.sleep(15)
    s.stop_flag.set()
    s.join(timeout=10)
    s.write()
    (ev / "summary.json").write_text(
        json.dumps(
            {"aborted": aborted, "results": results, "phases": B.summarise(s.rows)},
            indent=1,
        )
    )
    return 1 if aborted else 0


if __name__ == "__main__":
    sys.exit(main())
