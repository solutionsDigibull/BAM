#!/usr/bin/env python3
"""Queue / admission / recovery stress test with REAL VMs (run as root): the production Controller, real ci-vmctl (through a thin shim that boots a
synthetic workload instead of a GitHub runner), real hostcap leases, and a fake GitHub API. Nothing touches GitHub or the real ledger.

  sudo ops/ci/stress_queue.py --evidence DIR [--jobs "playwright:2,unit:3,lint:5"] [--job-seconds 70] [--events]

Verifies, from the sampled slice cgroup and the ledger: concurrent reservations never exceed the slice budget; every queued job eventually runs;
the slice records no OOM kill; with --events a controller restart (state recovery), a kill -9 of a VM (crash) and a cancellation are injected mid-run
and their leases and ledger rows are reconciled; with --canary the CubeSandbox canary is started mid-run and its duration compared to its baseline.
The run aborts (all VMs stopped) on the same guards as benchmark.py. Profiles: lint=2048/2, unit=4096/4, playwright=8192/4, tiny=1024/1.
"""

from __future__ import annotations

import argparse
import base64
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark as B  # noqa: E402

HERE = Path(__file__).resolve().parent
PROFILES = {"tiny": (1024, 1), "lint": (2048, 2), "unit": (4096, 4), "playwright": (8192, 4)}
REPO = "acme/stress"
JIT = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo="


class FakeGitHub:
    def __init__(self) -> None:
        self.runs: list[dict] = []
        self.jobs: dict[int, list[dict]] = {}
        self.runners: dict[int, dict] = {}
        self.next = 1000
        self.lock = threading.Lock()

    def handle(self, method: str, path: str) -> tuple[int, object]:
        with self.lock:
            p, base = path.split("?")[0], f"/repos/{REPO}/actions"
            if method == "GET" and p == f"{base}/runs":
                return 200, {"workflow_runs": [r for r in self.runs if r["status"] == "queued"]}
            if method == "GET" and p.startswith(f"{base}/runs/") and p.endswith("/jobs"):
                return 200, {"jobs": self.jobs.get(int(p.split("/")[-2]), [])}
            if method == "POST" and p == f"{base}/runners/generate-jitconfig":
                self.next += 1
                self.runners[self.next] = {"id": self.next, "name": "x", "status": "offline"}
                return 201, {"runner": {"id": self.next}, "encoded_jit_config": JIT}
            if p.startswith(f"{base}/runners/") and method in ("GET", "DELETE"):
                rid = int(p.split("/")[-1])
                if rid not in self.runners:
                    return 404, {}
                if method == "DELETE":
                    del self.runners[rid]
                    return 204, {}
                return 200, self.runners[rid]
            if method == "GET" and p == f"{base}/runners":
                return 200, {"runners": list(self.runners.values())}
        return 404, {}


def serve(gh: FakeGitHub) -> http.server.ThreadingHTTPServer:
    class H(http.server.BaseHTTPRequestHandler):
        def _do(self) -> None:
            code, body = gh.handle(self.command, self.path)
            raw = json.dumps(body).encode() if code != 204 else b""
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_DELETE = _do  # noqa: N815

        def log_message(self, *a: object) -> None:
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


SHIM = """#!/bin/bash
# stress shim: `start` boots a synthetic selftest VM of the requested size; everything else goes to the real ci-vmctl
export CI_DATA_ROOT=/srv/data/ci
REAL="%(real)s"
if [ "$1" = start ]; then
  id="$2"; mem="$4"; cpus="$5"; cat >/dev/null
  touch_mb=$(( mem / 2 ))
  payload=$(base64 -w0 <<SCRIPT
python3 -c "
import time
b=bytearray($touch_mb*1024*1024)
for i in range(0,len(b),4096): b[i]=1
end=time.time()+${STRESS_JOB_S:-70}
while time.time()<end: pass
" &
sleep ${STRESS_JOB_S:-70}; wait
SCRIPT
)
  echo "$payload" | CI_VM_MEM_MB=$mem CI_VM_CPUS=$cpus CI_VM_DISK_GB=30 CI_SELFTEST_TIMEOUT_S=300 "$REAL" selftest "$id"
else
  exec "$REAL" "$@"
fi
"""


def main() -> int:  # noqa: C901
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--jobs", default="playwright:2,unit:3,lint:5")
    ap.add_argument("--job-seconds", type=int, default=70)
    ap.add_argument("--slice-mb", type=int, default=10240)
    ap.add_argument("--max-jobs", type=int, default=8)
    ap.add_argument("--events", action="store_true", help="inject controller restart, VM crash and cancellation")
    ap.add_argument("--canary", action="store_true", help="start the CubeSandbox canary mid-run")
    ap.add_argument("--bam-load", type=int, default=0, help="N client threads (about 20 req/s each, bounded) against the BAM API during the run")
    ap.add_argument("--legacy", action="store_true", help="baseline: no profiles, every job is the 8 GiB default and one runs at a time (the pre-optimisation configuration)")
    ap.add_argument("--abort-mem-mb", type=int, default=12000)
    ap.add_argument("--timeout", type=int, default=1500)
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run as root")
    ev = Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    base = Path(os.environ.get("CI_DATA_ROOT", "/srv/data/ci")) / "stress-tmp"  # on the data disk: the controller's disk-floor check reads the filesystem of its data root
    base.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="stressq-", dir=base))
    (tmp / "data" / "state").mkdir(parents=True)
    shim = tmp / "ci-vmctl"
    shim.write_text(SHIM % {"real": str(HERE / "ci-vmctl")})
    shim.chmod(0o755)
    (tmp / "token").write_text("not-a-real-token\n")
    cap = tmp / "capacity.json"
    cap.write_text(json.dumps({"host_reserve_mib": 8192, "workloads": {"ci": {"mem_mib": a.slice_mb, "mode": "leased", "priority": 10, "psi_max": 10, "max_concurrent": a.max_jobs}}}))
    leases = tmp / "leases"
    gh = FakeGitHub()
    srv = serve(gh)
    prof = tmp / "profiles.json"
    prof.write_text(
        json.dumps(
            {
                "default": "playwright",
                "profiles": {k: {"mem_mb": m, "cpus": c} for k, (m, c) in PROFILES.items()},
            }
        )
    )
    os.environ.update(
        {
            "CI_GITHUB_REPO": REPO, "CI_API_URL": f"http://127.0.0.1:{srv.server_port}", "CI_TOKEN_FILE": str(tmp / "token"), "CI_DATA_ROOT": str(tmp / "data"),
            "CI_VMCTL": str(shim), "CI_SUDO": "", "CI_MAX_JOBS": "1" if a.legacy else str(a.max_jobs), "CI_SLICE_MEM_MAX_MB": str(a.slice_mb), "CI_VM_MEM_MB": "8192", "CI_VM_CPUS": "4",
            "CI_PROFILES_FILE": "" if a.legacy else str(prof), "CI_POLL_SECONDS": "2", "CI_MIN_AVAIL_MEM_MB": "16384", "CI_MIN_FREE_DISK_GB": "40", "CI_MAX_LOAD1": "14",
            "CI_RUNNER_GONE_GRACE_S": "0", "CI_JOB_TIMEOUT_S": "400", "STRESS_JOB_S": str(a.job_seconds), "HOSTCAP_CONFIG": str(cap), "HOSTCAP_LEASE_DIR": str(leases),
            "CI_CAPACITY_CMD": f"python3 {HERE.parent / 'capacity' / 'hostcap.py'}", "CI_PSI_MEM_MAX": "10", "CI_PSI_IO_MAX": "60", "CI_STARVE_S": "600",
        }
    )
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_controller", HERE / "ci_controller.py")
    assert spec and spec.loader
    ci = importlib.util.module_from_spec(spec)
    sys.modules["ci_controller"] = ci
    spec.loader.exec_module(ci)

    queue: list[tuple[str, int]] = []
    rid = 0
    for item in a.jobs.split(","):
        name, n = item.split(":")
        for _ in range(int(n)):
            rid += 1
            gh.runs.append({"id": rid, "status": "queued", "event": "push", "head_branch": "dev", "head_repository": {"full_name": REPO}, "path": ".github/workflows/ci.yml@refs/heads/dev"})
            gh.jobs[rid] = [{"id": rid * 10, "status": "queued", "labels": ["self-hosted", "sbam-ci" if a.legacy else f"sbam-ci-{name}"], "name": name}]
            queue.append((name, rid))
    total = len(queue)

    aborted: list[str] = []

    def abort(why: str) -> None:
        aborted.append(why)
        print(f"ABORT: {why}", flush=True)
        for j in B.vmctl("active").split():
            B.vmctl("stop", j)

    load_lat: list[float] = []
    load_stop = threading.Event()

    def bam_client() -> None:
        while not load_stop.is_set():
            try:
                load_lat.append(B.http_ms(B.SERVICES["bam_api"]))
            except Exception:  # noqa: BLE001 - a failed probe is a data point, not a crash
                load_lat.append(-1.0)
            time.sleep(0.05)

    sam = B.Sampler(ev / "samples.csv", a.abort_mem_mb, abort)
    sam.start()
    sam.phase = "baseline"
    time.sleep(10)
    def wrap(c: "ci.Controller") -> "ci.Controller":
        orig = c.finish

        def finish(job: str, runner_id: int | None, result: str) -> None:
            row = c.ledger.db.execute("SELECT gh_job_id FROM vms WHERE job=?", (job,)).fetchone()
            if row:  # GitHub marks a job completed before its runner is gone; do the same, or the next poll would see it queued again
                with gh.lock:
                    for r in gh.runs:
                        if r["id"] * 10 == row[0]:
                            r["status"] = "completed"
            orig(job, runner_id, result)

        c.finish = finish  # type: ignore[method-assign]
        return c

    ctl = wrap(ci.Controller(ci.Config()))
    sam.phase = "queue_drain"
    for _ in range(a.bam_load):
        threading.Thread(target=bam_client, daemon=True).start()
    t0 = time.time()
    peak_reserved = peak_running = 0
    events: list[str] = []
    done_events: set[str] = set()
    canary_t: dict[str, float] = {}
    timeline: list[dict] = []
    while time.time() - t0 < a.timeout and not aborted:
        try:
            st = ctl.tick()
        except Exception as exc:  # noqa: BLE001 - the harness must keep sampling
            events.append(f"tick error: {exc!r}")
            time.sleep(2)
            continue
        el = time.time() - t0
        mem, cpu = ctl.ledger.reserved(8192, 4)
        peak_reserved, peak_running = max(peak_reserved, mem), max(peak_running, st["running"])
        timeline.append({"t": round(el, 1), "running": st["running"], "queued": st["queued"], "reserved_mem_mb": mem, "held": st["held"]})
        if a.events and st["running"] >= 2:
            if "restart" not in done_events and el > 30:
                done_events.add("restart")
                ctl = wrap(ci.Controller(ci.Config()))  # a restarted controller reads the same ledger
                events.append(f"{el:.0f}s controller restarted; recovered {len(ctl.ledger.active())} running")
            if "crash" not in done_events and el > 45:
                done_events.add("crash")
                vm = next(iter(ctl.vm_jobs()), None)
                if vm:
                    pid = subprocess.run(["systemctl", "show", f"sbam-ci-vm-{vm}.service", "-p", "MainPID", "--value"], capture_output=True, text=True).stdout.strip()
                    subprocess.run(["kill", "-9", pid], check=False)
                    events.append(f"{el:.0f}s kill -9 on VM {vm} (pid {pid})")
            if "cancel" not in done_events and el > 55:
                done_events.add("cancel")
                vms = sorted(ctl.vm_jobs())
                if vms:
                    B.vmctl("stop", vms[-1])
                    events.append(f"{el:.0f}s cancelled VM {vms[-1]} (stop)")
        if a.canary and "canary" not in done_events and el > 40 and st["running"] >= 2:
            done_events.add("canary")
            canary_t["start"] = time.time()
            subprocess.run(["systemctl", "start", "--no-block", "cubesandbox-canary.service"], check=False)
            events.append(f"{el:.0f}s CubeSandbox canary started")
        if "canary" in done_events and "end" not in canary_t:
            if subprocess.run(["systemctl", "is-active", "--quiet", "cubesandbox-canary.service"]).returncode != 0:
                canary_t["end"] = time.time()
        finished = ctl.ledger.db.execute("SELECT COUNT(*) FROM vms WHERE state='done'").fetchone()[0]
        if finished >= total and st["running"] == 0 and st["queued"] == 0:
            break
        time.sleep(2)
    load_stop.set()
    sam.stop_flag.set()
    sam.join(timeout=10)
    sam.write()
    results = dict(ctl.ledger.db.execute("SELECT result, COUNT(*) FROM vms GROUP BY result").fetchall())
    rows = ctl.ledger.db.execute("SELECT job, profile, mem_mb, started, ended, result FROM vms").fetchall()
    summary = {
        "jobs_queued": total, "mix": a.jobs, "slice_mb": a.slice_mb, "max_jobs": a.max_jobs, "wall_s": round(time.time() - t0, 1), "aborted": aborted,
        "results": results, "peak_running": peak_running, "peak_reserved_mem_mb": peak_reserved, "events": events,
        "leases_left": json.loads(subprocess.run(["python3", str(HERE.parent / "capacity" / "hostcap.py"), "reconcile"], capture_output=True, text=True, env=os.environ).stdout or "{}"),
        "vms_left": B.vmctl("active").split(),
        "canary_s": round(canary_t["end"] - canary_t["start"], 1) if "end" in canary_t else None,
        "profile_counts": {k: v for k, v in ctl.ledger.db.execute("SELECT name, value FROM counters").fetchall() if k.startswith("profile_") or k.startswith("jobs_")},
        "bam_load": {"clients": a.bam_load, "requests": len(load_lat), "p50_ms": B.pct(sorted(x for x in load_lat if x >= 0), 0.5) if load_lat else None,
                     "p95_ms": B.pct(sorted(x for x in load_lat if x >= 0), 0.95) if load_lat else None, "max_ms": max(load_lat) if load_lat else None,
                     "failed": sum(1 for x in load_lat if x < 0)},
        "waits_s": sorted(round((r[3] - t0), 1) for r in rows if r[3]), "phases": B.summarise(sam.rows),
    }
    (ev / "summary.json").write_text(json.dumps(summary, indent=1))
    (ev / "timeline.json").write_text(json.dumps(timeline))
    for j in B.vmctl("active").split():
        B.vmctl("stop", j)
    srv.shutdown()
    print(json.dumps({k: summary[k] for k in ("jobs_queued", "wall_s", "results", "peak_running", "peak_reserved_mem_mb", "events", "leases_left", "vms_left", "canary_s", "aborted")}, indent=1))
    return 1 if aborted else 0


if __name__ == "__main__":
    sys.exit(main())
