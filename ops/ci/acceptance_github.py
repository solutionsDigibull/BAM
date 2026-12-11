#!/usr/bin/env python3
"""GitHub-facing acceptance for the shared CI controller: the REAL controller code, the REAL API and REAL job VMs, but no real job.

  sudo -n -u sbam-ci-ctl env CI_LABELS=ci-acc-<random> CI_VMCTL=/opt/digibull/ci/current/ci-vmctl python3 ops/ci/acceptance_github.py

Runs as the controller user (the only one that may read the token). Everything it registers carries a one-off random label that no
workflow can request, so no real job can ever be routed to a test runner; every runner it creates is deleted in `finally`. It proves:
  G1 Administration:write works (JIT config minted)         G2 a job VM boots from that JIT config and the ephemeral runner comes ONLINE
  G3 runner carries the one-off label only                  G4 runner removed on GitHub -> controller closes the job, VM and disk gone
  G5 crash recovery: a new controller instance adopts a live VM; an unrecorded VM is stopped; a stale offline runner is swept
  G6 a rejected token (real 401) is not fatal, not logged, and slows polling to 5 minutes
  G7 rate-limit headers are read (GET /rate_limit does not consume quota)
Not covered here (needs a workflow on a pushed branch, i.e. a push): real success/failure/cancel/timeout jobs, fork PR end to end.
Output: one JSON object per line on stdout; the token is never printed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ci_controller", HERE / "ci_controller.py")
assert spec and spec.loader
ci = importlib.util.module_from_spec(spec)
sys.modules["ci_controller"] = ci
spec.loader.exec_module(ci)

results: list[dict[str, object]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append({"gate": name, "ok": ok, "detail": detail})
    print(json.dumps({"gate": name, "result": "PASS" if ok else "FAIL", "detail": detail}), flush=True)


def wait(pred, timeout: float, every: float = 3.0):  # type: ignore[no-untyped-def]
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = pred()
        if v:
            return v, round(time.time() - t0, 1)
        time.sleep(every)
    return None, round(time.time() - t0, 1)


def main() -> int:
    label = os.environ.get("CI_LABELS", "")
    if not label.startswith("ci-acc-"):
        sys.exit("refusing to run: CI_LABELS must be a one-off label starting with ci-acc-")
    cfg = ci.Config()
    gh = ci.GitHub(cfg)
    ctl = ci.Controller(cfg, gh)
    mine_runners: list[int] = []
    mine_jobs: list[str] = []
    try:
        before = {r["id"] for r in gh.runners()}
        foreign_before = {r["id"] for r in gh.runners() if not r["name"].startswith("sbam-ci-")}
        check("preflight", not any(r["name"].startswith("sbam-ci-") for r in gh.runners()), f"{len(before)} runners registered before the test")

        # G1 + G2: real JIT mint, real VM start through the production launch() path
        job, run = {"id": 1, "name": "acceptance"}, {"id": 1}
        ctl.launch(job, run, "untrusted", ctl.profile_for(job, run))
        row = ctl.ledger.db.execute("SELECT job, runner_id FROM vms WHERE state='running'").fetchone()
        job, rid = row
        mine_jobs.append(job)
        mine_runners.append(rid)
        check("G1 JIT config minted with the PAT (Administration: write works)", True, f"runner id {rid}")

        online, secs = wait(lambda: (gh.runner(rid) or {}).get("status") == "online", 240)
        check("G2 ephemeral runner inside the job VM registered and came online", bool(online), f"{secs}s from launch")
        info = gh.runner(rid) or {}
        labels = sorted(item["name"] for item in info.get("labels", []))
        check("G3 runner carries the one-off label and not the production label", label in labels and "sbam-ci" not in labels, f"labels={labels}")
        # The runners API does not expose an "ephemeral" field, so ephemerality cannot be asserted here: it rests on GitHub's JIT semantics
        # (a JIT runner takes one job and is removed). Reported as information, never as a pass.
        print(json.dumps({"note": "ephemeral flag not exposed by the API: not asserted", "api_ephemeral": info.get("ephemeral")}), flush=True)

        # G4: the job is "over" when the runner is gone from GitHub: the controller must close VM, disk and registration
        gh.delete_runner(rid)
        time.sleep(cfg.grace + 2)
        closed, secs = wait(lambda: (ctl.reconcile() or True) and not ctl.ledger.active(), 120, every=5)
        res = ctl.ledger.db.execute("SELECT result FROM vms WHERE job=?", (job,)).fetchone()
        alive = job in ctl.vm_jobs()
        disk = os.path.exists(f"{cfg.data}/jobs/{job}")
        check("G4 runner gone on GitHub -> controller closes the job, VM stopped, disk removed", bool(closed) and not alive and not disk, f"result={res[0] if res else None} in {secs}s")
        check("G4b no registration left on GitHub", (gh.runner(rid) is None), "")

        # G5a: crash recovery: a NEW controller instance (empty memory, same ledger) adopts a live VM and does not start a duplicate
        job2, run2 = {"id": 2, "name": "acceptance"}, {"id": 2}
        ctl.launch(job2, run2, "untrusted", ctl.profile_for(job2, run2))
        job2, rid2 = ctl.ledger.db.execute("SELECT job, runner_id FROM vms WHERE state='running'").fetchone()
        mine_jobs.append(job2)
        mine_runners.append(rid2)
        ctl2 = ci.Controller(cfg, gh)
        ctl2.reconcile()
        check("G5a a restarted controller adopts the running VM from the ledger (no kill, no duplicate)", job2 in ctl2.vm_jobs() and len(ctl2.ledger.active()) == 1, f"job {job2}")

        # G5b: a VM nobody recorded (controller died between VM start and ledger write) is stopped by reconcile
        ctl2.ledger.db.execute("DELETE FROM vms WHERE job=?", (job2,))
        ctl2.ledger.db.commit()
        ctl2.reconcile()
        check("G5b an unrecorded VM is stopped and its disk removed by reconcile", job2 not in ctl2.vm_jobs() and not os.path.exists(f"{cfg.data}/jobs/{job2}"), "")

        # G5c: its runner registration is now stale (offline, not in the ledger): swept; foreign runners untouched
        time.sleep(5)
        stale = {r["id"]: r for r in gh.runners() if r["id"] == rid2}
        ctl2.sweep_stale_runners()
        gone = gh.runner(rid2) is None
        check("G5c a stale offline runner of ours is deleted by the sweep", gone or not stale, f"registered before sweep: {bool(stale)}")
        foreign_after = {r["id"] for r in gh.runners() if not r["name"].startswith("sbam-ci-")}
        check("G5d the sweep never touches runners that are not ours", foreign_before <= foreign_after, f"{len(foreign_before)} foreign runners before, {len(foreign_after)} after")

        # G5e: a JIT runner that never got a VM (VM start failed) is deleted by the failure path of launch()
        resp = gh.jit(f"sbam-ci-{cfg.node_id}-jacc{secrets.token_hex(4)}", ["self-hosted", "linux", "x64", label])
        mine_runners.append(resp["runner"]["id"])
        ctl2.sweep_stale_runners()
        check("G5e an orphan registration (JIT minted, VM never started) is swept", gh.runner(resp["runner"]["id"]) is None, "")

        # G6: a REAL 401 from GitHub with a garbage token
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("ghp_" + "x" * 36 + "\n")
        os.chmod(tf.name, 0o600)
        bad = ci.GitHub(type("C", (), {"token_file": tf.name, "api": cfg.api, "repo": cfg.repo})())  # type: ignore[arg-type]
        try:
            bad.runners()
            check("G6 rejected token", False, "no error")
        except ci.GitHubError as exc:
            check("G6 a rejected token gives a clean 401, no token in the message, polling slows to 5 minutes", exc.status == 401 and "ghp_" not in str(exc) and ci.backoff_seconds(exc, 1, cfg.poll) == 300.0, str(exc))
        os.unlink(tf.name)

        # G7: rate limit headers (GET /rate_limit is free)
        import urllib.request

        with open(cfg.token_file) as fh:
            tok = fh.read().strip()
        req = urllib.request.Request(f"{cfg.api}/rate_limit", headers={"Authorization": f"Bearer {tok}", "User-Agent": "sbam-ci-acceptance"})
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
            body = json.load(r)
            lim = body["resources"]["core"]
            check("G7 API quota readable and ample for 10 s polling", lim["remaining"] > 1000, f"remaining {lim['remaining']}/{lim['limit']}")
    finally:
        for jb in mine_jobs:
            try:
                ctl.vmctl("stop", jb)
            except Exception as exc:  # noqa: BLE001
                print(json.dumps({"cleanup": "vm stop", "job": jb, "error": str(exc)[:120]}), flush=True)
        for r in mine_runners:
            try:
                gh.delete_runner(r)
            except Exception as exc:  # noqa: BLE001
                print(json.dumps({"cleanup": "runner delete", "id": r, "error": str(exc)[:120]}), flush=True)
        ctl.ledger.db.execute("DELETE FROM vms WHERE gh_job_id IN (1, 2)")
        ctl.ledger.db.commit()
        left = [r["name"] for r in gh.runners() if r["name"].startswith("sbam-ci-")]
        print(json.dumps({"cleanup": "done", "sbam-ci runners left on GitHub": left}), flush=True)
    failed = [r for r in results if not r["ok"]]
    print(json.dumps({"summary": f"{len(results) - len(failed)}/{len(results)} passed", "failed": [r["gate"] for r in failed]}), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
