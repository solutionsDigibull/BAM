#!/usr/bin/env python3
"""Shared CI controller: queued GitHub Actions jobs -> one ephemeral, isolated KVM job VM each.

Polls the GitHub REST API (no inbound port, no webhook). For every queued job that asks for this service's label it
 1. decides the trust level from the run itself (fork PRs, `pull_request_target`, unknown events are never served; the release
    label is served only for pushes to the configured branches or release tags of THIS repository),
 2. applies admission control (concurrency cap, host memory, disk and load floors, an operator PAUSE file),
 3. mints a single-use JIT runner configuration (the token never enters the VM; the JIT config works for one runner and one job),
 4. asks the privileged helper `ci-vmctl` (through sudo, one command) to boot a VM from the read-only golden image,
 5. watches the VM: when the ephemeral runner has deregistered (job finished, failed or cancelled) or the VM is gone or too old, it
    stops the VM, removes its disk and deletes any leftover runner registration.
State is a small sqlite ledger, so a crash or restart of the controller recovers by reconciling ledger, VMs and GitHub. The VM's own
lifetime is capped by systemd, so even a dead controller cannot leave a job VM running forever.

Configuration: environment (see ops/ci/ci.env.example); the GitHub token is read from CI_TOKEN_FILE on every request and is never logged.
Usage: ci_controller.py [--once] [--status]
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import socket
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

log = logging.getLogger("ci")
ALLOWED_EVENTS = {
    "pull_request",
    "push",
    "schedule",
    "workflow_dispatch",
}  # never pull_request_target, workflow_run, issue_comment, ...
RUNNER_BASE_LABELS = {"self-hosted", "linux", "x64", "arm64"}  # labels every runner we mint carries besides its profile label
TAG = re.compile(r"^v\d+\.\d+\.\d+$")


def load_profiles(path: str, default_mem: int, default_cpus: int) -> tuple[dict, str]:
    """Runner profiles: {"default": name, "profiles": {name: {mem_mb, cpus, disk_gb?, est_s?}}}.
    A job picks its profile with the runs-on label `<CI_PROFILE_LABEL_PREFIX><name>` (default prefix `sbam-ci-`): GitHub gives a runner to ANY queued job whose
    labels it carries, so the size must travel in a label the job itself requests, never in a name the controller guesses. Jobs with only the legacy label
    get the default profile (the largest). No file = one profile built from CI_VM_MEM_MB / CI_VM_CPUS, the behaviour before profiles existed.
    """
    if not path:
        return {
            "default": {
                "mem_mb": default_mem,
                "cpus": default_cpus,
                "disk_gb": 0,
                "est_s": 0,
            }
        }, "default"
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    profiles = {}
    for name, p in doc["profiles"].items():
        mem, cpus, disk = int(p["mem_mb"]), int(p["cpus"]), int(p.get("disk_gb", 0))
        if not re.fullmatch(r"[a-z0-9]{1,12}", name) or name == "release":
            raise SystemExit(
                f"profile name {name!r}: lower-case letters/digits only, and not 'release'"
            )
        if not (512 <= mem <= 262144 and 1 <= cpus <= 128 and 0 <= disk <= 2048):
            raise SystemExit(f"profile {name}: mem_mb/cpus/disk_gb out of range")
        profiles[name] = {
            "mem_mb": mem,
            "cpus": cpus,
            "disk_gb": disk,
            "est_s": int(p.get("est_s", 0)),
        }
    default = doc["default"]
    if default not in profiles:
        raise SystemExit("profiles file: the default names an unknown profile")
    return profiles, default


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


class Config:
    def __init__(self) -> None:
        self.repo = env("CI_GITHUB_REPO", "")
        self.api = env("CI_API_URL", "https://api.github.com").rstrip("/")
        self.token_file = env("CI_TOKEN_FILE", "/srv/data/ci/secrets/github.token")
        self.label = env("CI_LABELS", "sbam-ci")
        self.release_label = env("CI_RELEASE_LABEL", "sbam-ci-release")
        self.release_refs = set(env("CI_RELEASE_REFS", "main").split())
        self.allow_forks = (
            env("CI_ALLOW_FORKS", "0") == "1"
        )  # default: code from forks never runs on this hardware
        self.dry_run = (
            env("CI_DRY_RUN", "0") == "1"
        )  # decide and log, never mint a runner or start a VM (boundary tests against real GitHub data)
        self.poll = float(env("CI_POLL_SECONDS", "10"))
        self.max_jobs = int(env("CI_MAX_JOBS", "1"))
        self.min_mem_mb = int(env("CI_MIN_AVAIL_MEM_MB", "16384"))
        self.min_disk_gb = int(env("CI_MIN_FREE_DISK_GB", "80"))
        self.max_load1 = float(env("CI_MAX_LOAD1", "14"))
        self.timeout = int(env("CI_JOB_TIMEOUT_S", "3600"))
        self.data = env("CI_DATA_ROOT", "/srv/data/ci")
        self.vmctl = env("CI_VMCTL", "/opt/digibull/ci/current/ci-vmctl")
        self.sudo = env("CI_SUDO", "sudo -n").split()
        self.grace = float(env("CI_RUNNER_GONE_GRACE_S", "30"))
        self.vm_mem_mb = int(env("CI_VM_MEM_MB", "8192"))
        self.slice_mem_mb = int(env("CI_SLICE_MEM_MAX_MB", "10240"))
        # optional host-level capacity governance (ADR 0059): empty = off. `<cmd> acquire ci <MiB> --id ...` reserves atomically before a launch,
        # `bind` attaches the VM unit afterwards, `release` undoes it when the start fails.
        self.capacity_cmd = shlex.split(env("CI_CAPACITY_CMD", ""))
        self.vm_cpus = int(env("CI_VM_CPUS", "4"))
        self.slice_cpus = int(
            env("CI_SLICE_CPUS", "0")
        )  # hardware threads the CI slice may promise to running jobs (0 = not enforced)
        self.psi_mem_max = float(
            env("CI_PSI_MEM_MAX", "10")
        )  # hold new jobs above this memory some-avg10 (%): early pressure signal
        self.psi_io_max = float(env("CI_PSI_IO_MAX", "40"))
        self.starve_s = float(
            env("CI_STARVE_S", "900")
        )  # a queued job waiting longer than this stops smaller jobs from jumping ahead
        self.profiles_file = env("CI_PROFILES_FILE", "")
        self.profile_prefix = env("CI_PROFILE_LABEL_PREFIX", "sbam-ci-")
        # node identity (second server): part of every runner name so a node only ever touches its own registrations
        node = re.sub(
            r"[^a-z0-9-]", "-", env("CI_NODE_ID", socket.gethostname()).lower()
        )[:20].strip("-")
        self.node_id = node or "node"
        self.race_check_s = float(
            env("CI_RACE_CHECK_S", "30")
        )  # after this age, confirm that GitHub gave OUR runner the job
        self.profiles, self.default_profile = load_profiles(
            self.profiles_file, self.vm_mem_mb, self.vm_cpus
        )

    def profile_labels(self) -> dict[str, str]:
        """runs-on label -> profile name (only when a profiles file is configured)."""
        if not self.profiles_file:
            return {}
        return {self.profile_prefix + n: n for n in self.profiles}

    def check(self) -> None:
        """Refuse a configuration that can only end in the kernel OOM-killing running jobs. Measured 2026-12-04: two 8 GiB job VMs under a
        10 GiB slice were both OOM-killed within 15 s (docs/evidence/ci-2026-12-04/failed-runs/benchmark-run1-*); one VM peaked at 7.4 GiB.
        """
        biggest = max(p["mem_mb"] for p in self.profiles.values())
        if biggest + 256 > self.slice_mem_mb:
            raise SystemExit(
                f"profile memory {biggest} MiB + 256 exceeds CI_SLICE_MEM_MAX_MB={self.slice_mem_mb}: that job could never run"
            )
        if (
            self.profiles_file
        ):  # profiles: concurrency is bounded per job by the memory fit in Controller.slot_hold, not by a fixed count
            return
        need = self.max_jobs * (self.vm_mem_mb + 256)  # guest RAM + QEMU overhead
        if need > self.slice_mem_mb:
            raise SystemExit(
                f"CI_MAX_JOBS={self.max_jobs} x (CI_VM_MEM_MB={self.vm_mem_mb} + 256) = {need} MiB exceeds CI_SLICE_MEM_MAX_MB={self.slice_mem_mb}: "
                "concurrent jobs would be OOM-killed by the slice; lower CI_MAX_JOBS or CI_VM_MEM_MB, or raise the slice ceiling (and the host budget)"
            )


class GitHubError(Exception):
    def __init__(
        self, status: int, what: str, retry_after: float | None = None
    ) -> None:
        super().__init__(f"GitHub {what}: HTTP {status}")
        self.status = status
        self.retry_after = retry_after  # seconds GitHub asked us to wait (Retry-After or x-ratelimit-reset), if it said


def retry_after_of(headers: object) -> float | None:
    """Seconds to wait from the rate-limit headers of an error response; numbers only, nothing else is read or kept."""
    get = getattr(headers, "get", lambda *_: None)
    try:
        if get("Retry-After") is not None:
            return max(0.0, float(get("Retry-After")))
        if get("x-ratelimit-remaining") == "0" and get("x-ratelimit-reset") is not None:
            return max(0.0, float(get("x-ratelimit-reset")) - time.time())
    except (TypeError, ValueError):
        return None
    return None


def backoff_seconds(exc: Exception, failures: int, poll: float) -> float:
    """How long the loop sleeps after a failed tick: honours GitHub's rate-limit answer, slows down on a rejected token, and backs off
    exponentially on anything else (capped), so an outage or a revoked token cannot turn into a request storm.
    """
    if isinstance(exc, GitHubError):
        if exc.retry_after is not None and exc.status in (403, 429):
            return min(max(exc.retry_after + 1, poll), 3600.0)
        if exc.status == 401:
            return 300.0  # token revoked or expired: nothing works until the owner replaces it; check again every 5 minutes
    return min(poll * (2 ** min(failures, 5)), 300.0)


class GitHub:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        with open(self.cfg.token_file, encoding="utf-8") as fh:
            token = fh.read().strip()
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.cfg.api}{path}", data=data, method=method)
        req.add_header("Authorization", f"Bearer {token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "sbam-ci-controller")
        try:
            with urllib.request.urlopen(
                req, timeout=30
            ) as resp:  # noqa: S310 - https (or the test server)
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise GitHubError(
                exc.code, f"{method} {path.split('?')[0]}", retry_after_of(exc.headers)
            ) from None  # never include headers or bodies in the message
        return json.loads(raw) if raw else {}

    def queued_runs(self) -> list[dict]:
        return self.call(
            "GET", f"/repos/{self.cfg.repo}/actions/runs?status=queued&per_page=50"
        ).get("workflow_runs", [])

    def run_jobs(self, run_id: int) -> list[dict]:
        return self.call(
            "GET",
            f"/repos/{self.cfg.repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100",
        ).get("jobs", [])

    def jit(self, name: str, labels: list[str]) -> dict:
        body = {
            "name": name,
            "runner_group_id": 1,
            "labels": labels,
            "work_folder": "_work",
        }
        return self.call(
            "POST", f"/repos/{self.cfg.repo}/actions/runners/generate-jitconfig", body
        )

    def job(self, job_id: int) -> dict | None:
        try:
            return self.call("GET", f"/repos/{self.cfg.repo}/actions/jobs/{job_id}")
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise

    def runner(self, runner_id: int) -> dict | None:
        try:
            return self.call(
                "GET", f"/repos/{self.cfg.repo}/actions/runners/{runner_id}"
            )
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise

    def delete_runner(self, runner_id: int) -> None:
        try:
            self.call("DELETE", f"/repos/{self.cfg.repo}/actions/runners/{runner_id}")
        except GitHubError as exc:
            if exc.status != 404:
                raise

    def runners(self) -> list[dict]:
        return self.call(
            "GET", f"/repos/{self.cfg.repo}/actions/runners?per_page=100"
        ).get("runners", [])


def trust_of(job: dict, run: dict, cfg: Config) -> tuple[str | None, str]:
    """-> (trust level or None, reason). Pure: this is the security decision."""
    labels = set(job.get("labels", []))
    if "self-hosted" not in labels or not (
        {cfg.label, cfg.release_label, *cfg.profile_labels()} & labels
    ):
        return None, "not our label"
    event = run.get("event", "")
    if event not in ALLOWED_EVENTS:
        return None, f"event {event!r} is never served by self-hosted runners"
    # fail closed: a run whose head repository is missing (GitHub omits it for a deleted fork) or differs is a fork; names compare case-insensitively
    head = ((run.get("head_repository") or {}).get("full_name") or "").lower()
    fork = head != cfg.repo.lower()
    if fork and not cfg.allow_forks:
        return (
            None,
            "fork pull request (the repository is public: fork code is never run on this hardware; CI_ALLOW_FORKS=1 overrides)",
        )
    if cfg.release_label in labels:
        ref = run.get("head_branch", "")
        if event in ("pull_request",) or fork:
            return None, "release label requested by a pull request or a fork"
        if ref not in cfg.release_refs and not TAG.match(ref or ""):
            return None, f"release label for ref {ref!r} is not allowed"
        return "release", "ok"
    return "untrusted", "fork" if fork else "ok"


class Ledger:
    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS vms (job TEXT PRIMARY KEY, gh_job_id INTEGER, run_id INTEGER, trust TEXT, runner_id INTEGER,"
            " started REAL, ended REAL, state TEXT, result TEXT)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER)"
        )
        have = {r[1] for r in self.db.execute("PRAGMA table_info(vms)")}
        for col in ("mem_mb", "cpus"):  # older ledgers lack the profile columns
            if col not in have:
                self.db.execute(f"ALTER TABLE vms ADD COLUMN {col} INTEGER")
        if "profile" not in have:
            self.db.execute("ALTER TABLE vms ADD COLUMN profile TEXT")
        self.db.commit()

    def bump(self, name: str) -> None:
        self.db.execute(
            "INSERT INTO counters VALUES (?,1) ON CONFLICT(name) DO UPDATE SET value=value+1",
            (name,),
        )
        self.db.commit()

    def reserved(self, default_mem: int, default_cpus: int) -> tuple[int, int]:
        """(MiB, threads) promised to running VMs; rows from before profiles count as the default size."""
        mem = cpu = 0
        for m, c in self.db.execute(
            "SELECT mem_mb, cpus FROM vms WHERE state='running'"
        ):
            mem += (m if m is not None else default_mem) + 256
            cpu += c if c is not None else default_cpus
        return mem, cpu

    def active(self) -> list[sqlite3.Row]:
        cur = self.db.execute(
            "SELECT job, gh_job_id, runner_id, started FROM vms WHERE state='running'"
        )
        return cur.fetchall()


class Controller:
    def __init__(self, cfg: Config, gh: GitHub | None = None) -> None:
        self.cfg, self.gh = cfg, gh or GitHub(cfg)
        cfg.check()
        self.ledger = Ledger(os.path.join(cfg.data, "state", "ci.db"))
        self.refused_logged: set[int] = set()
        self.first_seen: dict[int, float] = {}
        self.confirmed: set[str] = set()
        self.race_checked: dict[str, float] = {}
        self.tickets: set[str] = (
            set()
        )  # fair-queue tickets this controller holds at the shared governor

    # --- helpers around the privileged program -------------------------------------------------------------------------------
    def vmctl(self, *args: str, stdin: str | None = None) -> str:
        proc = subprocess.run(
            [*self.cfg.sudo, self.cfg.vmctl, *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"ci-vmctl {args[0]} failed: {proc.stderr.strip()[:300]}"
            )  # stdin (the JIT config) is never echoed
        return proc.stdout

    def vm_jobs(self) -> set[str]:
        return {
            line.strip() for line in self.vmctl("active").splitlines() if line.strip()
        }

    # --- admission ---------------------------------------------------------------------------------------------------------------
    def psi(self) -> tuple[float, float]:
        """(memory, io) 'some' avg10 pressure in percent: the earliest sign that the host is short of RAM or disk bandwidth."""
        out = []
        for kind in ("memory", "io"):
            try:
                with open(f"/proc/pressure/{kind}", encoding="utf-8") as fh:
                    m = re.search(r"avg10=([0-9.]+)", fh.readline())
                out.append(float(m.group(1)) if m else 0.0)
            except OSError:
                out.append(0.0)
        return out[0], out[1]

    def global_hold(self) -> str | None:
        """Reasons that hold EVERY job (None = the host can take work). Checked before each launch."""
        if os.path.exists(os.path.join(self.cfg.data, "state", "PAUSE")):
            return "paused by the operator (state/PAUSE)"
        with open("/proc/meminfo", encoding="utf-8") as fh:
            avail = next(
                int(line.split()[1]) // 1024
                for line in fh
                if line.startswith("MemAvailable")
            )
        if avail < self.cfg.min_mem_mb:
            return f"host memory {avail} MiB < floor {self.cfg.min_mem_mb} MiB"
        free = shutil.disk_usage(self.cfg.data).free // 2**30
        if free < self.cfg.min_disk_gb:
            return f"free disk {free} GiB < floor {self.cfg.min_disk_gb} GiB"
        if os.getloadavg()[0] > self.cfg.max_load1:
            return f"load {os.getloadavg()[0]:.1f} > {self.cfg.max_load1}"
        pm, pio = self.psi()
        if pm > self.cfg.psi_mem_max:
            return f"memory pressure {pm:.1f}% > {self.cfg.psi_mem_max}%"
        if pio > self.cfg.psi_io_max:
            return f"io pressure {pio:.1f}% > {self.cfg.psi_io_max}%"
        return None

    def slot_hold(self, prof: dict) -> str | None:
        """Reasons THIS job cannot start now although others (smaller) might: slice memory/cpu and job count. This is what turns 'two 8 GiB
        jobs both OOM-killed' into 'the second one waits'."""
        if len(self.ledger.active()) >= self.cfg.max_jobs:
            return "concurrency cap"
        mem, cpu = self.ledger.reserved(self.cfg.vm_mem_mb, self.cfg.vm_cpus)
        if mem + prof["mem_mb"] + 256 > self.cfg.slice_mem_mb:
            return f"slice memory: {mem} MiB promised + {prof['mem_mb'] + 256} MiB > {self.cfg.slice_mem_mb} MiB"
        if self.cfg.slice_cpus and cpu + prof["cpus"] > self.cfg.slice_cpus:
            return f"slice cpu: {cpu} + {prof['cpus']} threads > {self.cfg.slice_cpus}"
        return None

    def requested_profile(self, job: dict) -> tuple[str | None, str]:
        """(profile name, how) from the job's own labels. ('' , 'ambiguous') when it asks for two sizes: no single runner could match it."""
        hit = sorted(
            n
            for lab, n in self.cfg.profile_labels().items()
            if lab in set(job.get("labels", []))
        )
        if len(hit) > 1:
            return "", "ambiguous"
        if hit:
            return hit[0], "label"
        return None, "legacy"

    def profile_for(self, job: dict, run: dict) -> dict:
        name, how = self.requested_profile(job)
        if not name:
            name = (
                self.cfg.default_profile
            )  # legacy label: always the default (largest) profile, never a guess by job name
        return {
            **self.cfg.profiles[name],
            "name": name,
            "label": (
                (self.cfg.profile_prefix + name) if how == "label" else self.cfg.label
            ),
        }

    def capacity(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*self.cfg.capacity_cmd, *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def reconcile(self) -> None:
        alive = self.vm_jobs()
        known = {
            row[0]
            for row in self.ledger.db.execute(
                "SELECT job FROM vms WHERE state='running'"
            )
        }
        for orphan in (
            alive - known
        ):  # a VM nobody recorded (controller crashed between boot and ledger write)
            log.warning("stopping unrecorded VM %s", orphan)
            self.vmctl("stop", orphan)
        for job, _gh_job, runner_id, started in self.ledger.active():
            age = time.time() - started
            result = None
            if job not in alive:
                result = "vm-exit"
            elif age > self.cfg.timeout + 120:
                result = "timeout"
            elif (
                runner_id and age > self.cfg.grace and self.gh.runner(runner_id) is None
            ):
                result = "completed"  # the ephemeral runner deregistered itself: its one job is over
            elif (
                runner_id
                and age > self.cfg.race_check_s
                and self.lost_race(job, _gh_job, runner_id)
            ):
                result = "lost-race"
            if result:
                self.finish(job, runner_id, result)

    def lost_race(self, job: str, gh_job: int, runner_id: int) -> bool:
        """Two nodes (or a restarted controller) may both mint a runner for the same queued job; GitHub gives the job to one of them. Ours is useless if the job is
        running on another runner: stop it now instead of letting it idle until its timeout. Checked at most every 30 s per VM, never once confirmed.
        """
        if job in self.confirmed or time.time() - self.race_checked.get(job, 0) < 30:
            return False
        self.race_checked[job] = time.time()
        try:
            info = self.gh.job(gh_job)
        except (GitHubError, urllib.error.URLError, OSError):
            return False
        if not info or info.get("status") == "queued":
            return False
        if info.get("runner_id") in (None, runner_id):
            self.confirmed.add(job)
            return False
        log.warning(
            "job %s runs on runner %s, not ours (%s): this VM lost the race",
            gh_job,
            info.get("runner_id"),
            runner_id,
        )
        return True

    def finish(self, job: str, runner_id: int | None, result: str) -> None:
        try:
            self.vmctl("stop", job)
        finally:
            if runner_id:
                try:
                    self.gh.delete_runner(runner_id)
                except GitHubError as exc:
                    log.warning("could not delete runner %s: %s", runner_id, exc)
            self.ledger.db.execute(
                "UPDATE vms SET state='done', ended=?, result=? WHERE job=?",
                (time.time(), result, job),
            )
            self.ledger.db.commit()
            if (
                self.cfg.capacity_cmd
            ):  # free the host-wide reservation now (it would otherwise be reaped after its unit is gone)
                try:
                    self.capacity("release", job)
                except (OSError, subprocess.SubprocessError):
                    pass
            self.ledger.bump(f"jobs_{result.replace('-', '_')}")
            log.info("job VM %s finished: %s", job, result)

    def candidates(self) -> list[tuple[dict, dict, str]]:
        taken = {
            row[0]
            for row in self.ledger.db.execute(
                "SELECT gh_job_id FROM vms WHERE state='running'"
            )
        }
        out = []
        ours = {
            x.lower() for x in (self.cfg.label, self.cfg.release_label, *self.cfg.profile_labels())
        }
        poisoned: dict[str, int] = {}  # runner label -> a refused queued job that could take such a runner
        for run in self.gh.queued_runs():
            for job in self.gh.run_jobs(run["id"]):
                if job.get("status") != "queued" or job["id"] in taken:
                    continue
                trust, why = trust_of(job, run, self.cfg)
                if trust is None:
                    # GitHub gives a queued job to ANY idle runner whose labels cover it, not to the runner minted for it. A refused job that a
                    # runner of label L could take (fork, forbidden event, or just `runs-on: self-hosted`) therefore blocks minting L.
                    jl = {x.lower() for x in job.get("labels", [])}
                    for lab in ours:
                        if jl <= (RUNNER_BASE_LABELS | {lab}):
                            poisoned.setdefault(lab, job["id"])
                    if why != "not our label" and job["id"] not in self.refused_logged:
                        self.refused_logged.add(job["id"])
                        self.ledger.bump("jobs_refused")
                        log.warning(
                            "refusing job %s of run %s: %s", job["id"], run["id"], why
                        )
                    continue
                if self.requested_profile(job)[1] == "ambiguous":
                    if job["id"] not in self.refused_logged:
                        self.refused_logged.add(job["id"])
                        self.ledger.bump("jobs_refused")
                        log.warning(
                            "refusing job %s of run %s: it asks for more than one runner profile label",
                            job["id"],
                            run["id"],
                        )
                    continue
                if self.cfg.dry_run:
                    if job["id"] not in self.refused_logged:
                        self.refused_logged.add(job["id"])
                        self.ledger.bump("jobs_dry_run_accepted")
                        log.warning(
                            "dry-run: job %s of run %s WOULD be served (trust=%s, profile=%s); nothing started",
                            job["id"],
                            run["id"],
                            trust,
                            self.requested_profile(job)[0] or "default",
                        )
                    continue
                out.append((job, run, trust))
        if poisoned:
            keep = []
            for c in out:
                lab = self.profile_for(c[0], c[1])["label"].lower()
                if lab in poisoned:
                    if ("hold", lab, poisoned[lab]) not in self.refused_logged:
                        self.refused_logged.add(("hold", lab, poisoned[lab]))  # type: ignore[arg-type]
                        self.ledger.bump("jobs_held_untrusted_queued")
                        log.warning(
                            "holding runner label %s: refused job %s is queued and could take a runner of that label; cancel its run to resume",
                            lab,
                            poisoned[lab],
                        )
                    continue
                keep.append(c)
            out = keep
        return out

    def launch(
        self, job: dict, run: dict, trust: str, prof: dict
    ) -> str | None:  # noqa: C901
        """Start one VM. Returns a hold reason (job stays queued) or None when started."""
        job_id = "j" + uuid.uuid4().hex[:16]
        unit = f"sbam-ci-vm-{job_id}.service"
        if (
            self.cfg.capacity_cmd
        ):  # atomic host-wide reservation of the GUEST size; fail closed
            ticket = f"gh{job['id']}"  # the GitHub job is the queue entry: it keeps its fair-queue position across polls
            try:
                proc = self.capacity(
                    "acquire",
                    "ci",
                    str(prof["mem_mb"]),
                    "--id",
                    job_id,
                    "--cpus",
                    str(prof["cpus"]),
                    "--unit",
                    unit,
                    "--queue",
                    "--ticket",
                    ticket,
                    "--ttl",
                    str(prof.get("est_s") or self.cfg.timeout),
                    "--require",
                    "kvm",
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return f"capacity check failed ({type(exc).__name__}): held"
            self.tickets.add(ticket)
            if proc.returncode != 0:
                return (
                    "capacity: "
                    + (proc.stdout.strip().splitlines() or ["refused"])[0][:200]
                )
            self.tickets.discard(ticket)
        labels = [
            "self-hosted",
            "linux",
            "x64",
            prof["label"] if trust == "untrusted" else self.cfg.release_label,
        ]
        runner_id = None
        try:
            resp = self.gh.jit(f"sbam-ci-{self.cfg.node_id}-{job_id}", labels)
            runner_id = resp["runner"]["id"]
            self.vmctl(
                "start",
                job_id,
                trust,
                str(prof["mem_mb"]),
                str(prof["cpus"]),
                str(prof["disk_gb"]),
                stdin=resp["encoded_jit_config"],
            )
        except Exception:
            if runner_id:
                self.gh.delete_runner(runner_id)
            if self.cfg.capacity_cmd:
                self.capacity("release", job_id)
            self.ledger.bump("vm_start_failed")
            raise
        self.ledger.db.execute(
            "INSERT INTO vms (job, gh_job_id, run_id, trust, runner_id, started, state, mem_mb, cpus, profile)"
            " VALUES (?,?,?,?,?,?,'running',?,?,?)",
            (
                job_id,
                job["id"],
                run["id"],
                trust,
                runner_id,
                time.time(),
                prof["mem_mb"],
                prof["cpus"],
                prof["name"],
            ),
        )
        self.ledger.db.commit()
        self.ledger.bump("jobs_started")
        self.ledger.bump(f"profile_{prof['name']}")
        log.info(
            "started VM %s (%s, profile %s %d MiB/%d cpu) for job %s of run %s",
            job_id,
            trust,
            prof["name"],
            prof["mem_mb"],
            prof["cpus"],
            job["id"],
            run["id"],
        )
        return None

    def sweep_stale_runners(self) -> None:
        mine = {
            row[0]
            for row in self.ledger.db.execute(
                "SELECT runner_id FROM vms WHERE state='running'"
            )
        }
        for r in self.gh.runners():
            if (
                (
                    r["name"].startswith(f"sbam-ci-{self.cfg.node_id}-")
                    or re.fullmatch(
                        r"sbam-ci-j[0-9a-f]{16}", r["name"]
                    )  # registered by a release from before node ids
                )
                and r["id"] not in mine
                and r.get("status") == "offline"
            ):
                self.gh.delete_runner(r["id"])
                log.info("deleted stale offline runner %s", r["name"])

    def tick(self) -> dict:
        self.reconcile()
        held = None
        cands = self.candidates()
        now = time.time()
        ids = {c[0]["id"] for c in cands}
        self.first_seen = {k: v for k, v in self.first_seen.items() if k in ids}
        for job, _run, _trust in cands:
            self.first_seen.setdefault(job["id"], now)
        if (
            self.cfg.capacity_cmd
        ):  # a GitHub job that is no longer queued (cancelled, taken, finished) leaves the shared queue at once
            for gone in sorted(self.tickets - {f"gh{c[0]['id']}" for c in cands}):
                try:
                    self.capacity("cancel", gone)
                except (OSError, subprocess.SubprocessError):
                    pass
                self.tickets.discard(gone)
        started = 0
        cands.sort(
            key=lambda c: (self.first_seen[c[0]["id"]], c[0]["id"])
        )  # oldest first
        for job, run, trust in cands:
            held = self.global_hold()
            if held:
                break
            prof = self.profile_for(job, run)
            held = self.slot_hold(prof) or self.launch(job, run, trust, prof)
            if held is None:
                started += 1
                continue
            if held == "concurrency cap" or held.startswith("capacity check failed"):
                break
            # this job cannot start yet: smaller jobs behind it may (backfill), unless it has waited too long
            if now - self.first_seen[job["id"]] > self.cfg.starve_s:
                self.ledger.bump("queue_starving_head")
                break
        mem, cpu = self.ledger.reserved(self.cfg.vm_mem_mb, self.cfg.vm_cpus)
        status = {
            "time": time.time(),
            "node": self.cfg.node_id,
            "draining": os.path.exists(os.path.join(self.cfg.data, "state", "PAUSE")),
            "running": len(self.ledger.active()),
            "queued": len(cands) - started,
            "reserved_mem_mb": mem,
            "reserved_cpus": cpu,
            "held": held,
            "counters": dict(
                self.ledger.db.execute("SELECT name, value FROM counters").fetchall()
            ),
        }
        status_dir = os.path.join(
            self.cfg.data, "status"
        )  # world-readable, holds no secrets: the metrics job reads it
        os.makedirs(status_dir, exist_ok=True)
        tmp = os.path.join(status_dir, "status.json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(status, fh)
        os.replace(tmp, os.path.join(status_dir, "status.json"))
        return status


def main(argv: list[str]) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    cfg = Config()
    if not cfg.repo:
        sys.exit("CI_GITHUB_REPO is not set")
    ctl = Controller(cfg)
    if "--status" in argv:
        print(json.dumps({"active": [r[0] for r in ctl.ledger.active()]}))
        return 0
    swept = 0.0
    failures = 0
    while True:
        delay = cfg.poll
        try:
            ctl.tick()
            if time.time() - swept > 600:
                ctl.sweep_stale_runners()
                swept = time.time()
            failures = 0
        except (
            GitHubError,
            RuntimeError,
            OSError,
            urllib.error.URLError,
        ) as exc:  # keep serving: GitHub or the helper may hiccup
            failures += 1
            delay = backoff_seconds(exc, failures, cfg.poll)
            log.error("tick failed: %s (retry in %.0f s)", exc, delay)
        if "--once" in argv:
            return 0
        time.sleep(delay)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
