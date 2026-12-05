"""Host capacity governor (ops/capacity/hostcap.py, ADR 0056).

One dynamic pool: atomic leases, fair queue, backfill, nested guests, v2 compatibility.
"""

import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

_PATH = Path(__file__).parents[3] / "ops" / "capacity" / "hostcap.py"
spec = importlib.util.spec_from_file_location("hostcap", _PATH)
assert spec and spec.loader
hc = importlib.util.module_from_spec(spec)
sys.modules["hostcap"] = hc
spec.loader.exec_module(hc)

# the v2 file format (budgets) must keep working
V2: dict[str, Any] = {
    "host_reserve_mib": 8192,
    "workloads": {
        "bam": {"mem_mib": 14336, "mode": "fixed"},
        "cube": {"mem_mib": 9216, "mode": "fixed"},
        "dev": {"mem_mib": 18432, "mode": "fixed"},
        "ci": {"mem_mib": 10240, "mode": "leased", "psi_max": 10},
    },
}


def v3(**ci: Any) -> dict[str, Any]:
    return {
        "version": 3,
        "host_reserve_mib": 8192,
        "cpu_reserve_threads": 2,
        "runtimes": {
            "bam": {
                "floor_mib": 12000,
                "static_mib": 9000,
                "borrowable": True,
                "weight": 4,
                "observe": {"cgroup": "/nonexistent"},
            },
            "cube": {"floor_mib": 9000, "static_mib": 9000, "weight": 3},
            "ci": {
                "floor_mib": 0,
                "ceiling_mib": 16000,
                "weight": 1,
                "psi_max": 10,
                **ci,
            },
            "dev": {"floor_mib": 4000, "weight": 2},
        },
    }


@pytest.fixture(autouse=True)
def host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(hc, "mem_total_mib", lambda: 64039)
    monkeypatch.setattr(hc, "psi_some_avg10", lambda kind="memory": 0.0)
    monkeypatch.setattr(hc, "LEASE_DIR", tmp_path / "leases")
    monkeypatch.setattr(hc, "unit_alive", lambda unit: unit.startswith("alive-"))
    monkeypatch.setattr(hc, "hw_threads", lambda: 20)
    monkeypatch.setattr(hc, "capabilities", lambda: ["kvm", "psi"])
    monkeypatch.setattr(hc, "boot_id", lambda: "boot-A")
    with hc.Leases() as ls:  # the boot-time unit does this in production
        ls.init_state()


def lease(i: str, rt: str, mem: int, **kw: Any) -> dict[str, Any]:
    return {
        "runtime": rt,
        "id": i,
        "mem_mib": mem,
        "cpus": 0,
        "unit": f"alive-{i}",
        "t": 0,
        **kw,
    }


# ---- v2 compatibility and the budget check
def test_v2_budget_that_fits_passes() -> None:
    ok, why = hc.check(V2)
    assert ok and "fit the pool" in why


def test_v2_oversubscribed_floors_fail_loudly() -> None:
    bad = {
        **V2,
        "workloads": {**V2["workloads"], "dev": {"mem_mib": 40000, "mode": "fixed"}},
    }
    ok, why = hc.check(bad)
    assert not ok and "exceed the pool" in why


def test_v2_leased_workload_gets_only_what_fixed_ones_do_not_promise() -> None:
    assert hc.fits(V2, [], "ci", 8192)[0]
    ok, why = hc.fits(V2, [lease("a", "ci", 8192)], "ci", 8192)
    assert not ok and "ceiling" in why


def test_memory_pressure_holds_new_leases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hc, "psi_some_avg10", lambda kind="memory": 22.5)
    ok, why = hc.fits(V2, [], "ci", 4096)
    assert not ok and "pressure" in why


def test_unknown_runtime_is_refused() -> None:
    assert hc.fits(V2, [], "nope", 1)[0] is False


# ---- the dynamic pool: floors, borrowing, ceilings
def test_floors_of_others_are_protected_but_everything_else_is_shared() -> None:
    cfg = v3()
    # pool = 64039-8192 = 55847; protected: bam 12000 (observed unknown -> floor), cube 9000,
    # dev 4000 -> ci may take up to 30847 (the 16000 ceiling binds first)
    assert hc.fits(cfg, [], "ci", 16000)[0]
    assert not hc.fits(cfg, [], "ci", 16001)[0]
    cfg["runtimes"]["ci"]["ceiling_mib"] = 40000
    ok, why = hc.fits(cfg, [], "ci", 31000)
    assert not ok and "protected floors" in why


def test_unused_borrowable_floor_is_lent_but_a_non_borrowable_one_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = v3()
    cfg["runtimes"]["ci"]["ceiling_mib"] = 40000
    base = hc.fits(cfg, [], "ci", 31000)[1]
    assert "protected floors" in base
    monkeypatch.setattr(
        hc, "observed", lambda spec, cheap=False: 2000
    )  # bam really uses 2 GiB (x1.25 margin) but holds 9000 static
    # static reservation is always counted, so BAM's protected memory stays 9000;
    # only the unused part of the floor above max(reserved, observed*margin) is lent
    assert hc.protected(cfg, "bam", hc.reserved(cfg, [])) == 9000
    cfg["runtimes"]["bam"]["static_mib"] = 0
    assert hc.protected(cfg, "bam", hc.reserved(cfg, [])) == 2500
    assert (
        hc.protected(cfg, "cube", {"cube": 0, "bam": 0, "ci": 0, "dev": 0}) == 9000
    )  # not borrowable: the whole floor stays protected
    assert hc.fits(cfg, [], "ci", 31000)[0]


def test_borrowed_floor_is_returned_by_queueing_the_owner_not_by_killing() -> None:
    cfg = v3()
    cfg["runtimes"]["bam"]["static_mib"] = 0
    cfg["runtimes"]["ci"]["ceiling_mib"] = 40000
    leases = [lease("big", "ci", 45000)]  # CI borrowed far into the unused part of bam's floor
    ok, why = hc.fits(cfg, leases, "bam", 6000)
    assert not ok and (
        "pool" in why or "protected" in why
    )  # bam waits in the queue; nothing is killed


# ---- atomic reservation
def test_acquire_is_atomic_check_and_reserve() -> None:
    cfg = v3(ceiling_mib=8192)
    assert hc.acquire(cfg, None, "ci", 8192, "a", pid=1)[0]
    ok, why = hc.acquire(cfg, None, "ci", 8192, "b", pid=1)
    assert not ok and "ceiling" in why
    with hc.Leases() as ls:
        assert [r["id"] for r in ls.read()] == ["a"]


def test_concurrent_acquirers_never_oversubscribe() -> None:
    cfg = v3(ceiling_mib=8192)
    got: list[bool] = []
    ts = [
        threading.Thread(
            target=lambda i=i: got.append(hc.acquire(cfg, None, "ci", 4096, f"j{i}", pid=1)[0])
        )
        for i in range(8)
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sum(got) == 2


def test_cpu_ceiling_and_max_concurrent_are_enforced() -> None:
    cfg = v3(cpu_ceiling=8, max_concurrent=2)
    assert hc.acquire(cfg, None, "ci", 1024, "a", cpus=6, pid=1)[0]
    assert "cpu ceiling" in hc.acquire(cfg, None, "ci", 1024, "b", cpus=4, pid=1)[1]
    assert hc.acquire(cfg, None, "ci", 1024, "c", cpus=2, pid=1)[0]
    assert "max_concurrent" in hc.acquire(cfg, None, "ci", 1024, "d", cpus=0, pid=1)[1]


# ---- liveness and reconciliation
def test_dead_leases_and_orphaned_children_are_reaped_young_ones_kept() -> None:
    with hc.Leases() as ls:
        ls.write(
            [
                lease("live", "ci", 4096),
                lease("dead", "ci", 4096, unit="gone-1"),
                lease("fresh", "ci", 4096, unit="gone-2", t=time.time()),
                lease("child-of-dead", "ci", 512, parent="dead", unit="alive-c"),
            ]
        )
        ids = {r["id"] for r in ls.read()}
        assert ls.reaped == ["dead", "child-of-dead"]
    assert ids == {"live", "fresh"}


def test_pid_liveness() -> None:
    cfg = v3()
    hc.acquire(cfg, None, "ci", 1024, "mine", pid=os.getpid())
    with hc.Leases() as ls:
        rows = ls.read()
        rows.append(lease("ghost", "ci", 1024, unit="", pid=2**22 + 12345))
        ls.write(rows)
        assert {r["id"] for r in ls.read()} == {"mine"}


def test_bind_release_and_cancel_via_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfgp = tmp_path / "c.json"
    cfgp.write_text(json.dumps(v3()))
    assert hc.main(["acquire", "ci", "1024", "--id", "x", "--config", str(cfgp)]) == 0
    assert hc.main(["bind", "x", "--unit", "alive-x"]) == 0
    with hc.Leases() as ls:
        assert ls.read()[0]["unit"] == "alive-x"
    assert hc.main(["release", "x"]) == 0
    with hc.Leases() as ls:
        assert ls.read() == []


# ---- nested guests: no double counting, no overcommit of the parent
def test_nested_sandboxes_consume_the_parent_guest_not_the_host_pool() -> None:
    cfg = v3()
    assert hc.acquire(cfg, None, "cube", 8192, "cube-guest", unit="alive-g", inner_mib=7168)[0]
    for i in range(7):
        assert hc.acquire(
            cfg, None, "cube", 1024, f"sb{i}", parent="cube-guest", unit=f"alive-s{i}"
        )[0]
    ok, why = hc.acquire(cfg, None, "cube", 1024, "sb7", parent="cube-guest")
    assert not ok and "inner capacity" in why
    with hc.Leases() as ls:
        leases = ls.read()
    assert hc.reserved(cfg, leases)["cube"] == 9000 + 8192  # static + the guest, children not added


def test_children_vanish_with_their_parent_and_need_a_live_parent() -> None:
    cfg = v3()
    assert "not live" in hc.acquire(cfg, None, "cube", 1024, "sb", parent="nope")[1]
    hc.acquire(cfg, None, "cube", 8192, "g", unit="alive-g", inner_mib=4096)
    hc.acquire(cfg, None, "cube", 1024, "sb", parent="g", unit="alive-sb")
    assert hc.main(["release", "g"]) == 0
    with hc.Leases() as ls:
        assert ls.read() == []


# ---- weighted fair queue, backfill, starvation
def _tick(cfg: dict[str, Any], ident: str, rt: str, mem: int, ttl: float = 600) -> tuple[bool, str]:
    res: tuple[bool, str] = hc.acquire(
        cfg, None, rt, mem, f"l-{ident}", ticket=ident, queue=True, ttl=ttl, pid=1
    )
    return res


def _cfg_small() -> dict[str, Any]:
    cfg = v3(ceiling_mib=10000)
    cfg["runtimes"]["bam"].update(static_mib=0, floor_mib=0)
    cfg["runtimes"]["cube"].update(static_mib=0, floor_mib=0)
    cfg["runtimes"]["dev"].update(floor_mib=0, ceiling_mib=10000)
    cfg["runtimes"]["ci"]["psi_max"] = 100
    return cfg


def test_queued_requests_keep_their_place_and_are_served_when_room_appears() -> None:
    cfg = _cfg_small()
    assert _tick(cfg, "t1", "ci", 8000)[0]
    ok, why = _tick(cfg, "t2", "ci", 8000)
    assert not ok and "queue position 1" in why
    ok, why = _tick(cfg, "t2", "ci", 8000)  # a refresh does not move it
    assert not ok and "queue position 1" in why
    hc.main(["release", "l-t1"])
    assert _tick(cfg, "t2", "ci", 8000)[0]
    with hc.Leases() as ls:
        assert ls.tickets() == []


def test_weighted_fair_queue_serves_the_heavier_runtime_first_for_equal_requests() -> None:
    cfg = _cfg_small()
    cfg["runtimes"]["ci"]["ceiling_mib"] = 10000
    assert _tick(cfg, "run", "ci", 10000)[0]  # fills the pool for ci
    cfg["runtimes"]["dev"]["weight"] = 4
    cfg["runtimes"]["bam"]["weight"] = 1
    _tick(cfg, "a-bam", "bam", 30000)  # arrives first, cannot fit anyway because its size...
    hc.main(["cancel", "a-bam"])
    for i, rt in enumerate(["bam", "dev"]):
        hc.acquire(
            cfg, None, rt, 50000, f"x{i}", ticket=f"w{i}", queue=True, pid=1
        )  # too big to run: they only queue
        time.sleep(0.01)
    with hc.Leases() as ls:
        order = [
            t["id"] for t in sorted(ls.tickets(), key=lambda t: hc.order_key(cfg, t, time.time()))
        ]
    assert order == [
        "w1",
        "w0",
    ]  # dev (weight 4) has the smaller virtual finish time than bam (weight 1) for the same size


def test_conservative_backfill_lets_a_short_small_job_pass_but_not_one_that_delays_the_head() -> (
    None
):
    cfg = _cfg_small()
    now = time.time()
    with hc.Leases() as ls:
        ls.write([lease("r1", "ci", 6000, expires=now + 100, t=now)])
    assert not _tick(cfg, "head", "ci", 8000)[
        0
    ]  # needs 8000, only 4000 free until r1 ends in ~100 s
    ok, why = _tick(
        cfg, "long", "ci", 3000, ttl=100000
    )  # fits NOW but would hold room past r1's end -> the head would start later
    assert not ok and "would delay head" in why
    ok, why = _tick(
        cfg, "short", "ci", 3000, ttl=50
    )  # ends before r1 -> the head's earliest start is unchanged
    assert ok, why


def test_starving_head_blocks_all_backfill() -> None:
    cfg = _cfg_small()
    cfg["starve_s"] = 50
    now = time.time()
    with hc.Leases() as ls:
        ls.write([lease("r1", "ci", 6000, expires=now + 10, t=now)])
    _tick(cfg, "head", "ci", 8000)
    with hc.Leases() as ls:
        tk = ls.tickets()
        tk[0]["t"] = now - 100
        ls.write_tickets(tk)
    ok, why = _tick(cfg, "small", "ci", 1000, ttl=1)
    assert not ok and "no backfill" in why


def test_cancelled_and_dead_tickets_leave_the_queue() -> None:
    cfg = _cfg_small()
    hc.acquire(cfg, None, "ci", 50000, "x", ticket="big", queue=True, ttl=1)
    assert hc.main(["cancel", "big"]) == 0
    hc.acquire(cfg, None, "ci", 50000, "x", ticket="stale", queue=True, ttl=1)
    with hc.Leases() as ls:
        tk = ls.tickets()
        tk[0]["beat"] = time.time() - 5000
        ls.write_tickets(tk)
        assert ls.tickets() == []


def test_blocking_wait_times_out_then_succeeds_after_release() -> None:
    cfg = _cfg_small()
    hc.acquire(cfg, None, "ci", 10000, "first", pid=os.getpid())
    assert not hc.acquire(cfg, None, "ci", 10000, "second", pid=1, wait_s=0.5, poll_s=0.1)[0]
    threading.Timer(0.3, lambda: hc.main(["release", "first"])).start()
    t0 = time.time()
    assert hc.acquire(cfg, None, "ci", 10000, "third", pid=1, wait_s=5, poll_s=0.1)[0]
    assert time.time() - t0 < 3


# ---- capability-aware placement, discovery, wrapper
def test_missing_capability_is_refused_with_its_own_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfgp = tmp_path / "c.json"
    cfgp.write_text(json.dumps(v3()))
    assert hc.main(["fits", "ci", "1024", "--require", "gpu", "--config", str(cfgp)]) == 4
    assert hc.main(["fits", "ci", "1024", "--require", "kvm", "--config", str(cfgp)]) == 0


def test_init_scales_to_hardware_and_passes_its_own_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for mem in (131072, 64039, 16384):
        monkeypatch.setattr(hc, "mem_total_mib", lambda m=mem: m)
        cfg = hc.init_config(mem, 32)
        ok, why = hc.check(cfg)
        assert ok, why
        assert cfg["runtimes"]["ci"]["ceiling_mib"] >= 8192 + 256 or mem < 40000


def test_run_wrapper_releases_on_exit(tmp_path: Path) -> None:
    cfgp = tmp_path / "c.json"
    cfgp.write_text(json.dumps(v3()))
    assert hc.main(["run", "ci", "1024", "--config", str(cfgp), "--", "true"]) == 0
    with hc.Leases() as ls:
        assert ls.read() == []
    assert hc.main(["run", "ci", "99999", "--config", str(cfgp), "--", "true"]) == 3


# ---- hardening: corruption, lock, pid reuse, max lease, reclaim, emergency, shadow
def _ci_preemptible(**over: Any) -> dict[str, Any]:
    cfg = _cfg_small()
    cfg["runtimes"]["ci"].update(preemptible=True, priority=10, **over)
    cfg["runtimes"]["bam"].update(priority=100)
    return cfg


def test_a_corrupt_ledger_fails_closed_and_repair_moves_it_aside(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfgp = tmp_path / "c.json"
    cfgp.write_text(json.dumps(_cfg_small()))
    assert hc.main(["acquire", "ci", "1024", "--id", "a", "--config", str(cfgp)]) == 0
    (hc.LEASE_DIR / "leases.json").write_text("{not json")
    assert hc.main(["acquire", "ci", "1024", "--id", "b", "--config", str(cfgp)]) == 5
    assert "corrupt" in capsys.readouterr().out
    assert (
        hc.main(["fits", "ci", "1024", "--config", str(cfgp)]) == 5
    )  # nothing is granted on a ledger nobody can trust
    assert hc.main(["repair"]) == 0
    assert list(hc.LEASE_DIR.glob("leases.json.corrupt-*"))
    # repair never re-opens governed admission: the operator checks the guests, then initialises
    assert hc.main(["acquire", "ci", "1024", "--id", "b", "--config", str(cfgp)]) == 3
    assert hc.main(["init-ledger"]) == 0
    assert hc.main(["acquire", "ci", "1024", "--id", "b", "--config", str(cfgp)]) == 0


def test_a_wedged_lock_holder_times_out_instead_of_hanging_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hc, "LOCK_TIMEOUT_S", 0.3)
    with hc.Leases():
        t0 = time.time()
        with pytest.raises(hc.LedgerError):
            with hc.Leases():
                pass
    assert time.time() - t0 < 3


def test_a_reused_pid_does_not_keep_a_lease_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    me = os.getpid()
    row = {"pid": me, "pid_start": hc.pid_start(me), "t": 0}
    assert hc.alive(row)
    assert not hc.alive(
        {**row, "pid_start": hc.pid_start(me) + 12345}
    )  # same number, different process


def test_ttl_is_capped_by_the_runtime_maximum_lease() -> None:
    cfg = _cfg_small()
    cfg["runtimes"]["ci"]["max_lease_s"] = 100
    hc.acquire(cfg, None, "ci", 1024, "a", pid=os.getpid(), ttl=99999)
    with hc.Leases() as ls:
        lease = ls.read()[0]
    assert lease["expires"] - lease["t"] <= 100.001


def test_reclaim_plan_stops_only_preemptible_leases_lowest_priority_newest_first() -> None:
    cfg = _ci_preemptible()
    now = time.time()
    with hc.Leases() as ls:
        ls.write(
            [
                lease("old", "ci", 4000, t=now - 500, preemptible=True),
                lease("new", "ci", 4000, t=now - 10, preemptible=True),
                lease("prod", "dev", 2000),
            ]
        )
        leases = ls.read()
    plan = hc.reclaim_plan(cfg, leases, "bam", 5000)
    assert plan is not None and [x["id"] for x in plan] == ["new", "old"][: len(plan)]
    assert all(x["id"] != "prod" for x in plan)  # a non-preemptible lease is never a candidate
    assert hc.reclaim_plan(cfg, leases, "bam", 1000) == []  # already fits
    assert (
        hc.reclaim_plan(cfg, leases, "bam", 99999) is None
    )  # impossible even with everything stopped


def test_emergency_plans_for_a_production_request_that_waited_too_long_and_executes_only_when_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # pool 11,808 MiB: 9,000 leased + 5,000 asked does not fit
    monkeypatch.setattr(hc, "mem_total_mib", lambda: 20000)
    cfg = _ci_preemptible(ceiling_mib=10000)
    cfg["emergency"] = {"reclaim_after_s": 60}
    now = time.time()
    with hc.Leases() as ls:
        ls.write([lease("j1", "ci", 9000, t=now - 100, preemptible=True)])
        ls.write_tickets(
            [
                {
                    "id": "prod",
                    "runtime": "bam",
                    "mem_mib": 5000,
                    "cpus": 0,
                    "t": now - 120,
                    "beat": now,
                    "ttl": 900,
                    "vstart": 0,
                    "vfin": 1,
                }
            ]
        )
        out = hc.emergency(cfg, ls, execute=False)
        assert out["executed"] == [] and out["actions"][0]["plan"] == ["j1"]
        young = {
            "id": "prod2",
            "runtime": "bam",
            "mem_mib": 5000,
            "cpus": 0,
            "t": now,
            "beat": now,
            "ttl": 900,
            "vstart": 0,
            "vfin": 1,
        }
        ls.write_tickets([young])
        assert hc.emergency(cfg, ls, execute=False)["actions"] == []  # not waited long enough


def test_emergency_on_critical_memory_pressure_names_one_victim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _ci_preemptible()
    monkeypatch.setattr(hc, "psi_some_avg10", lambda kind="memory": 55.0)
    now = time.time()
    with hc.Leases() as ls:
        ls.write(
            [
                lease("a", "ci", 1000, t=now - 50, preemptible=True),
                lease("b", "ci", 1000, t=now - 5, preemptible=True),
                lease("d", "dev", 1000),
            ]
        )
        out = hc.emergency(cfg, ls, execute=False)
    assert out["actions"][0]["plan"] == ["b"]


def test_shadow_flags_a_runtime_that_uses_more_than_it_declares(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _cfg_small()
    cfg["runtimes"]["dev"]["observe"] = {"proc_regex": "x"}
    monkeypatch.setattr(hc, "observed", lambda spec, cheap=False: 6000 if spec else None)
    res = hc.shadow(cfg, [lease("d1", "dev", 1000)])
    assert res["any_under_declared"] and res["runtimes"]["dev"]["verdict"].startswith("UNDER")


def test_observation_commands_do_not_create_or_write_a_missing_ledger(tmp_path: Path) -> None:
    missing = tmp_path / "nope" / "capacity"
    with hc.Leases(missing, readonly=True) as ls:
        assert ls.read() == [] and ls.tickets() == []
    assert not missing.exists() and not missing.parent.exists()


def test_readonly_ledger_never_rewrites_reaped_rows(tmp_path: Path) -> None:
    (tmp_path / "leases.json").write_text(
        json.dumps(
            [
                {
                    "id": "gone",
                    "runtime": "ci",
                    "mem_mib": 1,
                    "pid": 2**22 + 12345,
                    "pid_start": 1,
                    "t": 0,
                }
            ]
        )
    )
    before = (tmp_path / "leases.json").read_text()
    with hc.Leases(tmp_path, readonly=True) as ls:
        assert ls.read() == [] and ls.reaped == ["gone"]
    assert (tmp_path / "leases.json").read_text() == before


def test_a_mutating_command_fails_closed_with_one_line_when_the_ledger_directory_is_unusable(
    tmp_path: Path,
) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(hc.LedgerError, match="not usable"):
        hc.Leases(blocker / "capacity")


# ---- S1 adapter mode: observe-only leases account for a runtime without ever governing it
def test_observe_only_adapter_records_a_lease_even_when_it_would_be_refused() -> None:
    cfg = v3()
    ok, msg = hc.acquire(cfg, None, "dev", 70000, "devvm-big", pid=os.getpid(), observe=True)
    assert ok and "would refuse" in msg
    with hc.Leases() as ls:
        rows = ls.read()
    assert rows and rows[0]["id"] == "devvm-big" and rows[0]["observe_only"] is True


def test_observe_only_leases_are_seen_by_ci_admission_so_ci_cannot_take_their_memory() -> None:
    cfg = v3()
    assert hc.acquire(cfg, None, "dev", 30000, "d1", pid=os.getpid(), observe=True)[0]
    with hc.Leases() as ls:
        ok, why = hc.fits(cfg, ls.read(), "ci", 30000, 0, "", ())
    assert not ok, why


def test_observe_only_never_queues_waits_or_blocks_on_capability_or_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = v3()
    ok, msg = hc.acquire(
        cfg, None, "dev", 100, "x", wait_s=5, queue=True, require=("gpu",), observe=True
    )
    assert ok
    with hc.Leases() as ls:
        assert ls.tickets() == []
    blocker = tmp_path / "f"
    blocker.write_text("x")
    monkeypatch.setattr(hc, "LEASE_DIR", blocker / "cap")
    ok, msg = hc.acquire(cfg, None, "dev", 100, "y", observe=True)
    assert ok and "not recorded" in msg
    with pytest.raises(hc.LedgerError):  # a governed (non-observer) request fails closed
        hc.acquire(cfg, None, "ci", 100, "z")


def test_an_observed_guest_that_crashes_is_reaped_and_its_nested_children_go_with_it() -> None:
    cfg = v3()
    assert hc.acquire(
        cfg, None, "dev", 6144, "guest", pid=2**22 + 777, observe=True, inner_mib=5000
    )[0]
    # expired young-lease grace: age the row, then read
    with hc.Leases() as ls:
        rows = ls.read()
        rows[0]["t"] = 0
        rows.append({**rows[0], "id": "child", "parent": "guest", "mem_mib": 100, "t": 0})
        ls.write(rows)
    with hc.Leases() as ls:
        assert ls.read() == [] and "guest" in ls.reaped


# ---- ledger health: a bad ledger must never read as free capacity
def _governed_ci(cfg: dict[str, Any] | None = None) -> tuple[bool, str]:
    ok, why = hc.acquire(cfg or v3(), None, "ci", 1024, "j1", pid=os.getpid())
    return bool(ok), str(why)


def test_a_fresh_uninitialised_ledger_refuses_governed_admission_but_not_observers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(hc, "LEASE_DIR", tmp_path / "fresh")
    ok, why = _governed_ci()
    assert not ok and "not initialised" in why
    assert hc.acquire(v3(), None, "dev", 100, "obs", observe=True)[0]  # observers are never blocked


def test_init_ledger_makes_admission_possible_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(hc, "LEASE_DIR", tmp_path / "fresh")
    with hc.Leases() as ls:
        assert ls.init_state() == "kept"
    assert _governed_ci()[0]
    with hc.Leases() as ls:
        assert ls.init_state() == "kept"
        assert [r["id"] for r in ls.read()] == ["j1"]  # same boot: leases are kept


def test_a_ledger_from_another_boot_is_never_trusted_and_is_moved_aside_by_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _governed_ci()[0]
    monkeypatch.setattr(
        hc, "boot_id", lambda: "boot-B"
    )  # a reboot wiped /run in real life; a persisted copy must not be believed
    ok, why = hc.acquire(v3(), None, "ci", 1024, "j2", pid=os.getpid())
    assert not ok and "previous boot" in why
    with hc.Leases() as ls:
        assert "stale ledger moved aside" in ls.init_state()
        assert ls.read() == []
    assert any(p.name.startswith("leases.json.stale-") for p in hc.LEASE_DIR.iterdir())
    assert hc.acquire(v3(), None, "ci", 1024, "j2", pid=os.getpid())[0]


def test_a_corrupt_state_marker_fails_closed_until_reinitialised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (hc.LEASE_DIR / "state.json").write_text("{not json")
    ok, why = _governed_ci()
    assert not ok and "corrupt" in why
    with hc.Leases() as ls:
        ls.init_state()
    assert _governed_ci()[0]


def test_repair_leaves_governed_admission_refused_until_init_ledger() -> None:
    (hc.LEASE_DIR / "leases.json").write_text("{broken")
    assert hc.main(["repair"]) == 0
    ok, why = _governed_ci()
    assert not ok and "not initialised" in why
    assert hc.main(["init-ledger"]) == 0 and _governed_ci()[0]


def test_an_adopted_adapter_runtime_that_runs_without_a_lease_makes_the_ledger_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = v3()
    cfg["runtimes"]["dev"]["adapter"] = True
    cfg["runtimes"]["dev"]["observe"] = {"proc_regex": "x"}
    monkeypatch.setattr(hc, "observed", lambda spec, cheap=False: 6000 if spec else None)
    ok, why = _governed_ci(cfg)
    assert not ok and "incomplete" in why and "dev" in why
    assert hc.acquire(cfg, None, "dev", 6000, "devvm", pid=os.getpid(), observe=True)[
        0
    ]  # the adapter registers it
    assert _governed_ci(cfg)[0]


def test_report_states_whether_the_ledger_can_be_trusted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert hc.report(v3())["ledger"]["trusted_for_admission"] is True
    monkeypatch.setattr(hc, "LEASE_DIR", tmp_path / "nothing")
    rep = hc.report(v3())
    assert (
        rep["ledger"]["trusted_for_admission"] is False
        and "not initialised" in rep["ledger"]["state"]
    )


def test_ledger_files_are_group_writable_so_every_runtime_user_can_share_them() -> None:
    assert _governed_ci()[0]
    for name in ("lock", "leases.json", "state.json"):
        assert (hc.LEASE_DIR / name).stat().st_mode & 0o060 == 0o060, name


def test_auto_init_recreates_a_lost_ledger_but_never_overrides_an_operator_hold_or_foreign_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(hc, "LEASE_DIR", tmp_path / "gone")
    assert (
        hc.main(["init-ledger", "--auto"]) == 0 and _governed_ci()[0]
    )  # directory lost at runtime: timer heals it
    # an operator repair leaves a hold that the timer must respect
    assert hc.main(["repair"]) == 0
    assert hc.main(["init-ledger", "--auto"]) == 0
    assert not _governed_ci()[0]
    assert (
        hc.main(["init-ledger"]) == 0 and _governed_ci()[0]
    )  # the operator command clears the hold
    # state from another boot is not auto-trusted either
    monkeypatch.setattr(hc, "boot_id", lambda: "boot-Z")
    assert hc.main(["init-ledger", "--auto"]) == 0
    ok, why = _governed_ci()
    assert not ok and "previous boot" in why


def test_a_missing_or_corrupt_capacity_config_refuses_governed_requests_but_never_blocks_observers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing, bad = tmp_path / "nope.json", tmp_path / "bad.json"
    bad.write_text("{broken")
    for cfgp in (missing, bad):
        assert hc.main(["acquire", "ci", "1", "--id", "a", "--config", str(cfgp)]) == 5
        assert "fail closed" in capsys.readouterr().out
        assert (
            hc.main(["acquire", "dev", "1", "--id", "o", "--observe", "--config", str(cfgp)]) == 0
        )
        assert "not recorded" in capsys.readouterr().out
