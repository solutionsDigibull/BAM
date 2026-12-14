"""The shared CI controller (ops/ci/ci_controller.py).

Covers trust decisions, admission, JIT runners, reconcile and crash recovery.

Real HTTP against a fake GitHub REST API in this process, and a fake `ci-vmctl` (a shell script that
records its calls). Names say which rule broke. The hardware side (qemu, nft, cgroups) is
exercised on the real host by ops/ci/acceptance.sh, not here.
"""

import http.server
import importlib.util
import json
import os
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

_PATH = Path(__file__).parents[3] / "ops" / "ci" / "ci_controller.py"
spec = importlib.util.spec_from_file_location("ci_controller", _PATH)
assert spec and spec.loader
ci = importlib.util.module_from_spec(spec)
sys.modules["ci_controller"] = ci
spec.loader.exec_module(ci)

REPO = "acme/app"
TOKEN = "ghp_SECRET_TOKEN_VALUE_FOR_TEST"  # noqa: S105
JIT = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo="  # base64, as GitHub returns it


class FakeGitHub:
    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []
        self.jobs: dict[int, list[dict[str, Any]]] = {}
        self.runners: dict[int, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.next_runner = 100
        self.jit_requests: list[dict[str, Any]] = []
        self.job_state: dict[int, dict[str, Any]] = {}
        self.fail_jobs = False
        self.fail_jit = False
        self.fail_all = 0  # answer every request with this status
        self.fail_headers: dict[str, str] = {}

    def handle(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        self.calls.append((method, path))
        if self.fail_all:
            return self.fail_all, {}
        p = path.split("?")[0]
        base = f"/repos/{REPO}/actions"
        if method == "GET" and p == f"{base}/runs":
            return 200, {"workflow_runs": [r for r in self.runs if r.get("status") == "queued"]}
        if method == "GET" and p.startswith(f"{base}/runs/") and p.endswith("/jobs"):
            return 200, {"jobs": self.jobs.get(int(p.split("/")[-2]), [])}
        if method == "POST" and p == f"{base}/runners/generate-jitconfig":
            self.jit_requests.append(body or {})
            if self.fail_jit:
                return 403, {}
            self.next_runner += 1
            self.runners[self.next_runner] = {
                "id": self.next_runner,
                "name": "x",
                "status": "offline",
            }
            return 201, {"runner": {"id": self.next_runner}, "encoded_jit_config": JIT}
        if p.startswith(f"{base}/runners/") and method in ("GET", "DELETE"):
            rid = int(p.split("/")[-1])
            if rid not in self.runners:
                return 404, {}
            if method == "DELETE":
                del self.runners[rid]
                return 204, {}
            return 200, self.runners[rid]
        if method == "GET" and p.startswith(f"{base}/jobs/"):
            if self.fail_jobs:
                return 500, {}
            jid = int(p.split("/")[-1])
            return 200, {
                "id": jid,
                **self.job_state.get(jid, {"status": "queued", "runner_id": None}),
            }
        if method == "GET" and p == f"{base}/runners":
            return 200, {"runners": list(self.runners.values())}
        return 404, {}


@pytest.fixture
def world(tmp_path: Path) -> Iterator[Any]:
    gh = FakeGitHub()
    seen_auth: list[str] = []

    class H(http.server.BaseHTTPRequestHandler):
        def _do(self) -> None:
            seen_auth.append(self.headers.get("Authorization", ""))
            n = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(n)) if n else None
            code, body = gh.handle(self.command, self.path, sent)
            raw = json.dumps(body).encode() if code != 204 else b""
            self.send_response(code)
            for hk, hv in (gh.fail_headers if gh.fail_all else {}).items():
                self.send_header(hk, hv)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_DELETE = _do  # noqa: N815

        def log_message(self, *a: Any) -> None:
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ctl_dir = tmp_path / "fakectl"
    ctl_dir.mkdir()
    (ctl_dir / "active.txt").write_text("")
    script = tmp_path / "ci-vmctl"
    script.write_text(f"""#!/bin/bash
D={ctl_dir}
case "$1" in
  active) cat $D/active.txt ;;
  start) echo "start $2 $3 stdin=$(cat | sha256sum | cut -c1-8)" >> $D/calls.log
         echo "$2" >> $D/active.txt ;;
  stop) echo "stop $2" >> $D/calls.log
        grep -vx "$2" $D/active.txt > $D/a.tmp || true; mv $D/a.tmp $D/active.txt ;;
esac
""")
    script.chmod(0o755)
    token = tmp_path / "token"
    token.write_text(TOKEN + "\n")
    data = tmp_path / "data"
    data.mkdir()
    keys = {
        "CI_GITHUB_REPO": REPO,
        "CI_API_URL": f"http://127.0.0.1:{srv.server_port}",
        "CI_TOKEN_FILE": str(token),
        "CI_DATA_ROOT": str(data),
        "CI_VMCTL": str(script),
        "CI_SUDO": "",
        "CI_MIN_AVAIL_MEM_MB": "1",
        "CI_MIN_FREE_DISK_GB": "0",
        "CI_MAX_LOAD1": "100000",
        "CI_RUNNER_GONE_GRACE_S": "0",
        "CI_MAX_JOBS": "1",
        "CI_PSI_MEM_MAX": "101",
        "CI_PSI_IO_MAX": "101",
    }
    old = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    (data / "state").mkdir()
    ctl = ci.Controller(ci.Config())

    class W:
        pass

    w = W()
    w.gh, w.ctl, w.dir, w.data, w.auth = gh, ctl, ctl_dir, data, seen_auth  # type: ignore[attr-defined]
    log_file = ctl_dir / "calls.log"
    w.calls = lambda: log_file.read_text().splitlines() if log_file.exists() else []  # type: ignore[attr-defined]
    yield w
    srv.shutdown()
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def queue(
    w: Any,
    run_id: int,
    job_id: int,
    labels: list[str],
    event: str = "push",
    branch: str = "main",
    head_repo: str = REPO,
) -> None:
    w.gh.runs.append(
        {
            "id": run_id,
            "status": "queued",
            "event": event,
            "head_branch": branch,
            "head_repository": {"full_name": head_repo},
        }
    )
    w.gh.jobs[run_id] = [{"id": job_id, "status": "queued", "labels": labels}]


CI_LABELS = ["self-hosted", "sbam-ci"]


def test_forks_are_served_only_when_explicitly_allowed() -> None:
    cfg = ci.Config()
    cfg.repo = REPO
    run = {
        "event": "pull_request",
        "head_branch": "x",
        "head_repository": {"full_name": "evil/app"},
    }
    assert ci.trust_of({"labels": CI_LABELS}, run, cfg)[0] is None
    cfg.allow_forks = True
    assert ci.trust_of({"labels": CI_LABELS}, run, cfg)[0] == "untrusted"


@pytest.mark.parametrize(
    ("labels", "event", "branch", "fork", "expected"),
    [
        (
            CI_LABELS,
            "pull_request",
            "feat",
            True,
            None,
        ),  # fork code never runs here by default
        (CI_LABELS, "pull_request", "feat", False, "untrusted"),
        (CI_LABELS, "push", "main", False, "untrusted"),
        (["self-hosted", "sbam-ci-release"], "push", "main", False, "release"),
        (["self-hosted", "sbam-ci-release"], "push", "v1.2.3", False, "release"),
        (["self-hosted", "sbam-ci-release"], "push", "feature", False, None),
        (["self-hosted", "sbam-ci-release"], "pull_request", "main", False, None),
        (["self-hosted", "sbam-ci-release"], "push", "main", True, None),
        (CI_LABELS, "pull_request_target", "main", False, None),
        (CI_LABELS, "workflow_run", "main", False, None),
        (CI_LABELS, "issue_comment", "main", False, None),
        (["ubuntu-latest"], "push", "main", False, None),
        (["sbam-ci"], "push", "main", False, None),  # no self-hosted label
    ],
)
def test_trust_decision_table(
    labels: list[str], event: str, branch: str, fork: bool, expected: str | None
) -> None:
    cfg = ci.Config()
    run = {
        "event": event,
        "head_branch": branch,
        "head_repository": {"full_name": "evil/app" if fork else REPO},
    }
    cfg.repo = REPO
    assert ci.trust_of({"labels": labels}, run, cfg)[0] == expected


def test_queued_job_boots_one_vm_with_a_single_use_runner_and_is_not_repeated(
    world: Any,
) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    assert (
        len(world.calls()) == 1
        and world.calls()[0].startswith("start j")
        and " untrusted " in world.calls()[0]
    )
    assert any(c[1].endswith("/generate-jitconfig") for c in world.gh.calls)
    world.ctl.tick()
    assert len([c for c in world.calls() if c.startswith("start")]) == 1


def test_jit_config_reaches_the_helper_only_on_stdin_never_in_argv_or_logs(
    world: Any, caplog: Any
) -> None:
    queue(world, 1, 11, CI_LABELS)
    with caplog.at_level("DEBUG"):
        world.ctl.tick()
    assert "stdin=" in world.calls()[0] and JIT not in "\n".join(world.calls())
    assert JIT not in caplog.text and TOKEN not in caplog.text


def test_a_fork_asking_for_release_is_refused(
    world: Any,
) -> None:
    queue(
        world,
        1,
        11,
        ["self-hosted", "sbam-ci-release"],
        event="push",
        head_repo="evil/app",
    )
    world.ctl.tick()
    assert world.calls() == []
    assert (
        world.ctl.ledger.db.execute(
            "SELECT value FROM counters WHERE name='jobs_refused'"
        ).fetchone()[0]
        == 1
    )


def test_release_vms_are_not_started_by_the_controller_when_helper_refuses(
    world: Any,
) -> None:
    # ci-vmctl refuses release VMs on this host; a failing helper must not leave a runner behind.
    (world.dir.parent / "ci-vmctl").write_text(
        '#!/bin/bash\n[ "$1" = active ] && exit 0\necho nope >&2; exit 1\n'
    )
    queue(world, 1, 11, ["self-hosted", "sbam-ci-release"])
    with pytest.raises(RuntimeError):
        world.ctl.tick()
    assert world.gh.runners == {}


def test_concurrency_cap_holds_the_second_job(world: Any) -> None:
    queue(world, 1, 11, CI_LABELS)
    queue(world, 2, 22, CI_LABELS)
    world.ctl.tick()
    assert len([c for c in world.calls() if c.startswith("start")]) == 1
    assert world.ctl.tick()["held"] == "concurrency cap"


def test_runner_deregistered_means_job_over_vm_is_stopped_and_registration_deleted(
    world: Any,
) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    world.gh.runners.clear()  # an ephemeral runner removes itself after its one job
    world.ctl.tick()
    assert [c for c in world.calls() if c.startswith("stop")]
    assert world.ctl.ledger.db.execute("SELECT state, result FROM vms").fetchone() == (
        "done",
        "completed",
    )


def test_vm_that_vanished_is_cleaned_up_and_its_runner_deleted(world: Any) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    (world.dir / "active.txt").write_text(
        ""
    )  # VM gone (killed by systemd at its time limit, or crashed)
    world.gh.runs.clear()  # the job was taken meanwhile (a still-queued one would get a new VM)
    world.ctl.tick()
    assert world.gh.runners == {}
    assert world.ctl.ledger.db.execute("SELECT result FROM vms").fetchone()[0] == "vm-exit"


def test_vm_older_than_the_limit_is_stopped_even_if_the_runner_still_exists(
    world: Any,
) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    world.ctl.ledger.db.execute("UPDATE vms SET started=?", (time.time() - 10**6,))
    world.ctl.ledger.db.commit()
    world.ctl.tick()
    assert world.ctl.ledger.db.execute("SELECT result FROM vms").fetchone()[0] == "timeout"


def test_controller_restart_recovers_from_ledger_and_stops_unrecorded_vms(
    world: Any,
) -> None:
    (world.dir / "active.txt").write_text(
        "jorphanunrecorded\n"
    )  # booted, then the controller died before writing the ledger
    world.ctl.tick()
    assert "stop jorphanunrecorded" in world.calls()
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    again = ci.Controller(ci.Config())  # a restarted process reads the same ledger
    assert len(again.ledger.active()) == 1
    again.tick()
    assert len([c for c in world.calls() if c.startswith("start")]) == 1


@pytest.mark.parametrize("what", ["pause", "memory", "disk", "load"])
def test_admission_control_holds_jobs_without_starting_a_vm(world: Any, what: str) -> None:
    queue(world, 1, 11, CI_LABELS)
    if what == "pause":
        (world.data / "state" / "PAUSE").write_text("")
    elif what == "memory":
        world.ctl.cfg.min_mem_mb = 10**9
    elif what == "disk":
        world.ctl.cfg.min_disk_gb = 10**9
    else:
        world.ctl.cfg.max_load1 = -1
    held = world.ctl.tick()["held"]
    assert held and world.calls() == []


def test_github_errors_never_carry_the_token_and_are_not_fatal(world: Any) -> None:
    world.gh.fail_jit = True
    queue(world, 1, 11, CI_LABELS)
    with pytest.raises(ci.GitHubError) as exc:
        world.ctl.tick()
    assert TOKEN not in str(exc.value) and "403" in str(exc.value)
    assert all(a == f"Bearer {TOKEN}" for a in world.auth)  # sent to the API, and only there


def test_stale_offline_runners_of_this_node_are_swept_but_others_are_not(world: Any) -> None:
    node = world.ctl.cfg.node_id
    world.gh.runners.update(
        {
            1: {"id": 1, "name": f"sbam-ci-{node}-jold", "status": "offline"},
            2: {"id": 2, "name": "someone-elses-runner", "status": "offline"},
            3: {"id": 3, "name": f"sbam-ci-{node}-jbusy", "status": "online"},
            4: {"id": 4, "name": "sbam-ci-othernode-jstale", "status": "offline"},  # another node's
            5: {
                "id": 5,
                "name": "sbam-ci-j0123456789abcdef",
                "status": "offline",
            },  # pre-node-id release
        }
    )
    world.ctl.sweep_stale_runners()
    assert set(world.gh.runners) == {2, 3, 4}  # a node never deletes another node's registrations


def _age_ledger(world: Any, seconds: int) -> None:
    world.ctl.ledger.db.execute("UPDATE vms SET started = started - ?", (seconds,))
    world.ctl.ledger.db.commit()


def test_a_vm_whose_job_runs_on_another_runner_lost_the_race_and_is_stopped(world: Any) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    (job_id,) = [r[0] for r in world.ctl.ledger.active()]
    runner = next(iter(world.gh.runners))
    world.gh.job_state[11] = {
        "status": "in_progress",
        "runner_id": 999,
    }  # another node's runner got it
    _age_ledger(world, 60)
    world.ctl.cfg.grace = 10**6  # isolate this rule from the 'runner gone' rule
    world.ctl.tick()
    assert f"stop {job_id}" in world.calls()
    row = world.ctl.ledger.db.execute("SELECT result FROM vms WHERE job=?", (job_id,)).fetchone()
    assert row[0] == "lost-race" and runner not in world.gh.runners


def test_a_vm_that_owns_its_job_is_confirmed_and_never_rechecked(world: Any) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    (job_id,) = [r[0] for r in world.ctl.ledger.active()]
    runner = next(iter(world.gh.runners))
    world.gh.job_state[11] = {"status": "in_progress", "runner_id": runner}
    _age_ledger(world, 60)
    world.ctl.cfg.grace = 10**6
    world.ctl.tick()
    assert job_id in world.ctl.confirmed and [r[0] for r in world.ctl.ledger.active()] == [job_id]
    n = sum(1 for m, p in world.gh.calls if p.endswith("/actions/jobs/11"))
    world.ctl.race_checked.clear()
    world.ctl.tick()
    assert sum(1 for m, p in world.gh.calls if p.endswith("/actions/jobs/11")) == n


def test_a_still_queued_job_is_not_a_lost_race_and_a_github_error_is_not_fatal(world: Any) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    _age_ledger(world, 60)
    world.ctl.cfg.grace = 10**6
    world.gh.job_state[11] = {"status": "queued", "runner_id": None}
    world.ctl.tick()
    assert len(world.ctl.ledger.active()) == 1
    world.ctl.race_checked.clear()
    world.gh.fail_jobs = True
    world.ctl.tick()
    assert len(world.ctl.ledger.active()) == 1


def test_two_nodes_sharing_one_github_queue_converge_on_one_runner_per_job(
    tmp_path: Path, world: Any
) -> None:
    """SIMULATION of a second server: a second controller polls the same fake GitHub.

    Own ledger, own helper, own node id. Both may start a VM for the same queued job;
    once GitHub hands the job to one runner, the other node's VM is stopped and its
    runner deleted, and no node touches the other's runner.
    """
    a = world
    b_data = tmp_path / "node-b-data"
    (b_data / "state").mkdir(parents=True)
    b_ctl_dir = tmp_path / "node-b-ctl"
    b_ctl_dir.mkdir()
    (b_ctl_dir / "active.txt").write_text("")
    script = b_ctl_dir / "ci-vmctl"
    script.write_text(Path(a.ctl.cfg.vmctl).read_text().replace(str(a.dir), str(b_ctl_dir)))
    script.chmod(0o755)
    saved = {k: os.environ.get(k) for k in ("CI_DATA_ROOT", "CI_VMCTL", "CI_NODE_ID")}
    os.environ.update(
        {"CI_DATA_ROOT": str(b_data), "CI_VMCTL": str(script), "CI_NODE_ID": "node-b"}
    )
    try:
        b_ctl = ci.Controller(ci.Config())
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def b_calls() -> list[str]:
        f = b_ctl_dir / "calls.log"
        return f.read_text().splitlines() if f.exists() else []

    assert a.ctl.cfg.node_id != b_ctl.cfg.node_id == "node-b"
    queue(a, 1, 11, CI_LABELS)
    a.ctl.tick()
    b_ctl.tick()  # sees the same queued job and starts its own VM for it
    assert (
        len([c for c in a.calls() if c.startswith("start")]) == 1
        and len([c for c in b_calls() if c.startswith("start")]) == 1
    )
    runners = {r["id"]: r for r in a.gh.runners.values()}
    a_runner = a.ctl.ledger.active()[0][2]
    a.gh.job_state[11] = {
        "status": "in_progress",
        "runner_id": a_runner,
    }  # GitHub gave the job to node A's runner
    a.gh.runs[0]["status"] = "in_progress"  # and the run leaves the queued list, as on GitHub
    for c in (a.ctl, b_ctl):
        c.ledger.db.execute("UPDATE vms SET started = started - 60")
        c.ledger.db.commit()
        c.cfg.grace = 10**6
    a.ctl.tick()
    b_ctl.tick()
    assert len(a.ctl.ledger.active()) == 1 and len(b_ctl.ledger.active()) == 0
    assert any(c.startswith("stop") for c in b_calls()) and not any(
        c.startswith("stop") for c in a.calls()
    )
    assert set(a.gh.runners) == {a_runner} and len(runners) == 2


def test_rate_limited_github_makes_the_loop_wait_for_the_reset_not_hammer(
    world: Any,
) -> None:
    world.gh.fail_all = 429
    world.gh.fail_headers = {"Retry-After": "120"}
    queue(world, 1, 11, CI_LABELS)
    with pytest.raises(ci.GitHubError) as exc:
        world.ctl.tick()
    assert exc.value.status == 429 and exc.value.retry_after == 120.0
    assert ci.backoff_seconds(exc.value, 1, 10.0) == 121.0
    assert world.calls() == []  # no VM was started on a failed tick


def test_primary_rate_limit_403_uses_the_reset_header_and_is_capped_at_one_hour() -> None:
    soon = ci.GitHubError(
        403,
        "GET /x",
        ci.retry_after_of(
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(time.time() + 600)}
        ),
    )
    assert 598 <= ci.backoff_seconds(soon, 1, 10.0) <= 602
    far = ci.GitHubError(403, "GET /x", 10**6)
    assert ci.backoff_seconds(far, 1, 10.0) == 3600.0
    plain_403 = ci.GitHubError(
        403, "POST /x", None
    )  # a permission error, not a limit: ordinary exponential backoff
    assert ci.backoff_seconds(plain_403, 1, 10.0) == 20.0


def test_revoked_token_401_slows_polling_to_five_minutes(world: Any) -> None:
    world.gh.fail_all = 401
    with pytest.raises(ci.GitHubError) as exc:
        world.ctl.tick()
    assert TOKEN not in str(exc.value)
    assert ci.backoff_seconds(exc.value, 1, 10.0) == 300.0


def test_outage_backs_off_exponentially_with_a_ceiling_and_a_vm_is_never_started() -> None:
    err = ci.GitHubError(502, "GET /x")
    waits = [ci.backoff_seconds(err, n, 10.0) for n in range(1, 9)]
    assert waits == [20.0, 40.0, 80.0, 160.0, 300.0, 300.0, 300.0, 300.0]
    assert ci.retry_after_of({"Retry-After": "not-a-number"}) is None


def test_running_job_vm_is_still_reaped_when_github_is_down(world: Any) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    (world.dir / "active.txt").write_text("")  # the VM died while GitHub is unreachable
    world.gh.fail_all = 503
    with pytest.raises(ci.GitHubError):
        world.ctl.tick()  # reconcile closes the dead VM's row before asking GitHub
    assert world.ctl.ledger.active() == []


def _fake_capacity(world: Any, rc: int, say: str = "") -> Path:
    script = world.dir / "hostcap"
    script.write_text(
        f'#!/bin/bash\necho "$@" >> {world.dir}/cap.log\n'
        f"[ \"$1\" = acquire ] && {{ echo '{say}'; exit {rc}; }}\nexit 0\n"
    )
    script.chmod(0o755)
    world.ctl.cfg.capacity_cmd = [str(script)]
    return Path(world.dir) / "cap.log"


def test_adr0056_capacity_hook_refusal_holds_the_job_and_starts_no_vm(
    world: Any,
) -> None:
    _fake_capacity(world, 3, "host: 61000 MiB reserved")
    queue(world, 1, 11, CI_LABELS)
    status = world.ctl.tick()
    assert status["held"].startswith("capacity: host: 61000") and world.calls() == []


def test_adr0056_capacity_hook_grant_reserves_atomically_then_starts_the_vm(
    world: Any,
) -> None:
    log = _fake_capacity(world, 0)
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    lines = log.read_text().splitlines()
    assert any(
        ln.startswith("acquire ci 8192 --id j") and "--unit sbam-ci-vm-j" in ln for ln in lines
    )
    assert len([c for c in world.calls() if c.startswith("start")]) == 1


def test_adr0056_a_broken_capacity_hook_fails_closed(world: Any) -> None:
    world.ctl.cfg.capacity_cmd = ["/nonexistent/hostcap"]
    queue(world, 1, 11, CI_LABELS)
    status = world.ctl.tick()
    assert "capacity check failed" in status["held"] and world.calls() == []


def test_concurrency_that_cannot_fit_the_slice_is_refused_at_startup() -> None:
    """Measured: two 8 GiB VMs in a 10 GiB slice were both OOM-killed; refuse that config."""
    cfg = ci.Config()
    cfg.max_jobs, cfg.vm_mem_mb, cfg.slice_mem_mb = 2, 8192, 10240
    with pytest.raises(SystemExit) as exc:
        cfg.check()
    assert "OOM-killed" in str(exc.value)
    cfg.vm_mem_mb = 4096  # two 4 GiB VMs (+256 each) fit
    cfg.check()


def _profiles(world: Any) -> None:
    path = world.dir / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "default": "large",
                "profiles": {
                    "small": {"mem_mb": 2048, "cpus": 2},
                    "medium": {"mem_mb": 4096, "cpus": 4},
                    "large": {"mem_mb": 8192, "cpus": 4},
                },
            }
        )
    )
    cfg = world.ctl.cfg
    cfg.profiles_file = str(path)
    cfg.profiles, cfg.default_profile = ci.load_profiles(str(path), 8192, 4)
    cfg.max_jobs = 10


def _queue_named(world: Any, run_id: int, job_id: int, profile: str | None) -> None:
    """A queued job whose runs-on asks for the profile label (None = only the legacy label)."""
    queue(
        world,
        run_id,
        job_id,
        ["self-hosted", f"sbam-ci-{profile}" if profile else "sbam-ci"],
    )


def test_the_profile_comes_from_the_label_the_job_requests_never_from_its_name(
    world: Any,
) -> None:
    _profiles(world)
    ctl = world.ctl
    run: dict[str, Any] = {}
    assert (
        ctl.profile_for({"labels": ["self-hosted", "sbam-ci-small"], "name": "unit"}, run)["name"]
        == "small"
    )
    assert (
        ctl.profile_for({"labels": ["self-hosted", "sbam-ci-medium"], "name": "lint"}, run)[
            "mem_mb"
        ]
        == 4096
    )
    # only the legacy label: the default (largest) profile whatever the job is called
    legacy = ctl.profile_for({"labels": ["self-hosted", "sbam-ci"], "name": "lint"}, run)
    assert legacy["name"] == "large" and legacy["label"] == "sbam-ci"
    assert ctl.requested_profile({"labels": ["self-hosted", "sbam-ci-small", "sbam-ci-large"]}) == (
        "",
        "ambiguous",
    )


def test_each_job_gets_a_runner_that_carries_exactly_its_own_profile_label(
    world: Any,
) -> None:
    """GitHub gives a runner to a job only if the runner has ALL of the job's labels.

    The controller mints each runner with the one profile label of the job it is
    launched for (and no other profile label), so a heavy job can never be matched
    to an undersized runner.
    """
    _profiles(world)
    world.ctl.cfg.slice_mem_mb = 20000
    script = Path(world.ctl.cfg.vmctl)
    script.write_text(
        script.read_text().replace(
            'start) echo "start $2 $3 ',
            'start) echo "sized $4" >> $D/calls.log; echo "start $2 $3 ',
        )
    )
    for run_id, profile in enumerate(["small", "large", "medium"], start=1):
        _queue_named(world, run_id, run_id * 10, profile)
    world.ctl.tick()
    labels = [set(r["labels"]) for r in world.gh.jit_requests]
    assert sorted(len(x) for x in labels) == [4, 4, 4]
    assert {frozenset(x - {"self-hosted", "linux", "x64"}) for x in labels} == {
        frozenset({"sbam-ci-small"}),
        frozenset({"sbam-ci-large"}),
        frozenset({"sbam-ci-medium"}),
    }
    assert sorted(c for c in world.calls() if c.startswith("sized")) == [
        "sized 2048",
        "sized 4096",
        "sized 8192",
    ]


def test_a_job_asking_for_two_sizes_is_refused_not_guessed(world: Any) -> None:
    _profiles(world)
    queue(world, 1, 11, ["self-hosted", "sbam-ci-small", "sbam-ci-large"])
    world.ctl.tick()
    assert world.calls() == [] and world.gh.jit_requests == []


def test_an_unknown_profile_label_is_not_served(world: Any) -> None:
    _profiles(world)
    queue(world, 1, 11, ["self-hosted", "sbam-ci-huge"])
    world.ctl.tick()
    assert world.calls() == []


def test_vmctl_receives_the_profile_size(world: Any) -> None:
    _profiles(world)
    script = Path(world.ctl.cfg.vmctl)
    text = script.read_text().replace(
        'start) echo "start $2 $3 ',
        'start) echo "sized $4 $5 $6" >> $D/calls.log; echo "start $2 $3 ',
    )
    script.write_text(text)
    _queue_named(world, 1, 11, "medium")
    world.ctl.tick()
    assert "sized 4096 4 0" in world.calls()


def test_slice_memory_fit_queues_the_big_job_and_lets_small_ones_backfill(
    world: Any,
) -> None:
    _profiles(world)
    world.ctl.cfg.slice_mem_mb = 10240
    _queue_named(world, 1, 11, None)  # legacy label: large 8192 (+256)
    world.ctl.tick()
    _queue_named(world, 2, 22, "large")  # large: does not fit next to the first one
    _queue_named(
        world, 3, 33, "small"
    )  # small: 2048 + 256 fits in the remaining 1792? no: 8448 + 2304 > 10240
    status = world.ctl.tick()
    started = [c for c in world.calls() if c.startswith("start")]
    assert len(started) == 1 and status["held"].startswith("slice memory")
    assert status["queued"] == 2 and status["reserved_mem_mb"] == 8448


def test_small_jobs_run_side_by_side_where_two_large_ones_could_not(world: Any) -> None:
    _profiles(world)
    world.ctl.cfg.slice_mem_mb = 10240
    for i in range(1, 5):
        _queue_named(world, i, i * 11, "small")
    status = world.ctl.tick()
    assert (
        len([c for c in world.calls() if c.startswith("start")]) == 4
    )  # 4 x (2048 + 256) = 9216 <= 10240
    assert status["held"] is None and status["reserved_mem_mb"] == 9216


def test_backfill_passes_a_blocked_head_but_not_a_starving_one(world: Any) -> None:
    _profiles(world)
    world.ctl.cfg.slice_mem_mb = 10240
    _queue_named(world, 1, 11, "medium")  # 4096 + 256
    world.ctl.tick()
    _queue_named(world, 2, 22, "large")  # large 8192 + 256: blocked (4352 + 8448 > 10240)
    _queue_named(world, 3, 33, "small")
    world.ctl.tick()
    assert (
        len([c for c in world.calls() if c.startswith("start")]) == 2
    )  # lint backfilled past the blocked head
    # now a head that has waited past the starvation limit: nothing passes it
    world.ctl.cfg.starve_s = 0
    world.ctl.first_seen[22] = 0.0
    _queue_named(world, 4, 44, "small")
    world.ctl.tick()
    assert len([c for c in world.calls() if c.startswith("start")]) == 2
    assert world.ctl.ledger.db.execute(
        "SELECT value FROM counters WHERE name='queue_starving_head'"
    ).fetchone()


def test_profile_that_can_never_fit_the_slice_is_refused_at_startup(world: Any) -> None:
    _profiles(world)
    world.ctl.cfg.slice_mem_mb = 4096
    with pytest.raises(SystemExit) as exc:
        world.ctl.cfg.check()
    assert "could never run" in str(exc.value)


@pytest.mark.parametrize(
    "bad",
    [
        {"mem_mb": 64, "cpus": 2},
        {"mem_mb": 2048, "cpus": 0},
        {"mem_mb": 2048, "cpus": 2, "disk_gb": -1},
    ],
)
def test_profile_values_are_range_checked(tmp_path: Path, bad: dict[str, int]) -> None:
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"default": "x", "profiles": {"x": bad}}))
    with pytest.raises(SystemExit):
        ci.load_profiles(str(path), 8192, 4)


def test_profile_names_are_restricted_and_the_default_must_exist(
    tmp_path: Path,
) -> None:
    for doc in (
        {
            "default": "x",
            "profiles": {"x": {"mem_mb": 2048, "cpus": 2}},
            "extra": 1,
        },  # fine
    ):
        path = tmp_path / "ok.json"
        path.write_text(json.dumps(doc))
        ci.load_profiles(str(path), 8192, 4)
    for bad in (
        {"default": "x", "profiles": {"release": {"mem_mb": 2048, "cpus": 2}}},
        {"default": "x", "profiles": {"X-1": {"mem_mb": 2048, "cpus": 2}}},
        {"default": "nope", "profiles": {"x": {"mem_mb": 2048, "cpus": 2}}},
    ):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(bad))
        with pytest.raises(SystemExit):
            ci.load_profiles(str(path), 8192, 4)


def test_old_ledger_without_profile_columns_is_migrated(tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / "state" / "ci.db"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE vms (job TEXT PRIMARY KEY, gh_job_id INTEGER, run_id INTEGER,"
        " trust TEXT, runner_id INTEGER,"
        " started REAL, ended REAL, state TEXT, result TEXT)"
    )
    con.execute("INSERT INTO vms VALUES ('old',1,1,'untrusted',1,0,NULL,'running',NULL)")
    con.commit()
    con.close()
    led = ci.Ledger(str(db))
    assert led.reserved(8192, 4) == (
        8192 + 256,
        4,
    )  # a pre-profile VM counts as the default size


def test_memory_pressure_holds_every_job_before_any_vm_starts(world: Any) -> None:
    queue(world, 1, 11, CI_LABELS)
    world.ctl.cfg.psi_mem_max = 5.0
    world.ctl.psi = lambda: (12.5, 0.0)
    held = world.ctl.tick()["held"]
    assert held.startswith("memory pressure") and world.calls() == []


def test_held_job_keeps_a_fair_queue_ticket_and_is_cancelled_when_github_drops_it(
    world: Any,
) -> None:
    log = _fake_capacity(world, 3, "pool: full")
    queue(world, 1, 11, CI_LABELS)
    world.ctl.tick()
    lines = log.read_text().splitlines()
    assert any("--queue --ticket gh11" in ln and "--require kvm" in ln for ln in lines)
    assert world.ctl.tickets == {"gh11"}
    world.gh.runs.clear()  # the job was cancelled on GitHub
    world.ctl.tick()
    assert "cancel gh11" in log.read_text().splitlines()
    assert world.ctl.tickets == set()


@pytest.mark.parametrize(
    "head",
    [
        None,
        {},
        {"full_name": None},
        {"full_name": ""},
        {"full_name": "evil/BAM"},
        {"full_name": REPO + "-fork"},
    ],
)
def test_a_run_without_a_provable_same_repository_head_is_treated_as_a_fork(head: object) -> None:
    cfg = ci.Config()
    cfg.repo = REPO
    run: dict[str, object] = {"event": "pull_request", "head_branch": "x"}
    if head is not None:
        run["head_repository"] = head
    assert ci.trust_of({"labels": ["self-hosted", "sbam-ci-xs"]}, run, cfg)[0] is None


def test_same_repository_is_recognised_case_insensitively_and_other_events_stay_refused() -> None:
    cfg = ci.Config()
    cfg.repo = REPO
    ok = {
        "event": "pull_request",
        "head_branch": "x",
        "head_repository": {"full_name": REPO.upper()},
    }
    assert ci.trust_of({"labels": CI_LABELS}, ok, cfg)[0] == "untrusted"
    for ev in (
        "pull_request_target",
        "workflow_run",
        "issue_comment",
        "workflow_call",
        "repository_dispatch",
    ):
        assert ci.trust_of({"labels": CI_LABELS}, {**ok, "event": ev}, cfg)[0] is None


def test_dry_run_decides_and_counts_but_never_mints_a_runner_or_starts_a_vm(world: Any) -> None:
    world.ctl.cfg.dry_run = True
    queue(world, 1, 11, CI_LABELS, event="pull_request", head_repo="evil/BAM")  # fork: refused
    queue(world, 2, 22, CI_LABELS, event="pull_request")  # same repository: would be served
    world.ctl.tick()
    world.ctl.tick()
    counters = dict(world.ctl.ledger.db.execute("SELECT name, value FROM counters"))
    assert counters.get("jobs_refused") == 1 and counters.get("jobs_dry_run_accepted") == 1
    assert world.calls() == []
    assert not world.ctl.ledger.db.execute("SELECT 1 FROM vms").fetchall()


def test_a_refused_job_that_a_runner_could_take_holds_minting_for_that_label(world: Any) -> None:
    # a fork job asking for our label could take the runner minted for the trusted push job
    queue(world, 1, 11, CI_LABELS, event="pull_request", head_repo="evil/BAM")
    queue(world, 2, 22, CI_LABELS, event="push")
    for _ in range(3):
        world.ctl.tick()
    assert world.calls() == []  # held, nothing started while the fork job is queued
    world.gh.runs[:] = [r for r in world.gh.runs if r["id"] != 1]  # its run is cancelled/denied
    world.ctl.tick()
    assert any(c.startswith("start") for c in world.calls())


def test_a_bare_self_hosted_job_holds_every_label_but_a_hosted_job_holds_nothing(
    world: Any,
) -> None:
    queue(world, 1, 11, ["self-hosted"], event="pull_request", head_repo="evil/BAM")
    queue(world, 2, 22, CI_LABELS, event="push")
    world.ctl.tick()
    assert world.calls() == []
    world.gh.runs[:] = [r for r in world.gh.runs if r["id"] != 1]
    queue(
        world, 3, 33, ["ubuntu-latest"], event="pull_request", head_repo="evil/BAM"
    )  # hosted: GitHub's own runner, irrelevant to us
    world.ctl.tick()
    assert any(c.startswith("start") for c in world.calls())
