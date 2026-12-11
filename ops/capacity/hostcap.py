#!/usr/bin/env python3
"""Host capacity governor: ONE dynamic resource pool shared by every runtime on this machine (ADR 0059). No permanent partitions.

  hostcap.py detect                         hardware + capabilities of THIS node (RAM, threads, cgroup v2, PSI, kvm, nested virt, io scheduler, zram)
  hostcap.py init [--out F] [--force]       starting config scaled to the detected hardware
  hostcap.py check                          the promised floors must fit the pool (exit 1 if not)
  hostcap.py fits RUNTIME MIB [--cpus N]    would it fit right now? (advisory) exit 3 + reason
  hostcap.py acquire RUNTIME MIB --id ID [--cpus N] [--unit U|--pid P] [--ttl S] [--parent LEASE] [--require cap,cap]
                    [--wait S | --queue --ticket T] [--weight W]
        ATOMIC check+reserve under one flock. --wait blocks in the queue (the caller owns the ticket by pid); --queue never blocks: the ticket persists
        across calls (refreshed by each call, cancelled with `cancel`, dropped after its ttl) so a polling controller keeps its queue position.
        Exit 0 = lease exists, 3 = not now (reason on stdout), 4 = this node lacks a required capability.
  hostcap.py bind ID --unit U|--pid P       attach the liveness handle after the VM/process started
  hostcap.py release ID | cancel TICKET     free a lease / withdraw a queued request
  hostcap.py run RUNTIME MIB [--cpus N] [--wait S] -- CMD...      reserve, run, release (a killed wrapper's lease is reaped)
  hostcap.py leases | queue | reconcile | report

Model (capacity.json, version 3):
  host_reserve_mib, cpu_reserve_threads        never promised to anyone
  runtimes.<name>:
    floor_mib       memory guaranteed to the runtime: nobody else may take it. A floor that is `borrowable` can be lent to others up to what the runtime
                    does NOT need: protected = min(floor, max(reserved, observed x borrow_margin)); lending is only safe because every lent lease is
                    bounded by --ttl and the owner's own requests queue behind it (earliest-start is computed, see backfill).
    ceiling_mib     hard limit on the runtime's reservations (a kernel limit such as sbam-ci.slice MemoryMax must be >= it: raise both only after measurement)
    static_mib      memory the runtime holds without asking (BAM containers): counted as reserved
    weight          share in weighted fair queueing between runtimes;  priority: sacrifice/pressure order (higher = protected longer), not queue order
    psi_max         hold NEW leases of this runtime above this memory pressure (some avg10, %);  max_concurrent;  cpu_floor, cpu_ceiling (threads)
    observe         {"cgroup": path} | {"proc_regex": re} | {"docker_prefix": [..]} (reporting; cgroup/proc_regex also feed borrowing)
  A v2 file (`workloads` with mem_mib/mode fixed|leased) is read as floor=mem_mib,static=mem_mib (fixed) or ceiling=mem_mib (leased), borrowable=false.
Queue: weighted fair queueing (virtual finish time = start + size/weight) minus an aging credit; the head goes first; a later request may BACKFILL only if it
fits now and does not delay ANY earlier waiting request (earliest-start of each earlier request, computed from the leases' expiry estimates, is unchanged);
a request waiting longer than starve_s blocks all backfill. Nested guests: a lease with --parent consumes the parent's `inner_mib`, never the host pool
(no double counting; the parent can never be over-committed by its children).
Liveness: a lease lives while its systemd unit is active or its pid exists, plus a 60 s grace after creation.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = os.environ.get("HOSTCAP_CONFIG", "/etc/digibull/capacity.json")
LEASE_DIR = Path(os.environ.get("HOSTCAP_LEASE_DIR", "/run/digibull/capacity"))
PENDING_S = 60.0
LOCK_TIMEOUT_S = 10.0
MAX_LEASE_S = 7200.0
STARVE_S = 900.0
AGING_V = 32.0  # virtual MiB-per-weight credited per second of waiting
BORROW_MARGIN = 1.25
DEFAULT_TTL_S = 3600.0
TICKET_TTL_S = 900.0


# ---------------------------------------------------------------- hardware


def meminfo() -> dict[str, int]:
    out: dict[str, int] = {}
    for line in open("/proc/meminfo", encoding="utf-8"):
        k, v = line.split(":")
        out[k] = int(v.split()[0]) // 1024
    return out


def mem_total_mib() -> int:
    return meminfo()["MemTotal"]


def hw_threads() -> int:
    return os.cpu_count() or 1


def _read(p: str) -> str | None:
    try:
        return Path(p).read_text().strip()
    except OSError:
        return None


def capabilities() -> list[str]:
    caps = []
    if os.access("/dev/kvm", os.R_OK | os.W_OK):
        caps.append("kvm")
    for p in (
        "/sys/module/kvm_intel/parameters/nested",
        "/sys/module/kvm_amd/parameters/nested",
    ):
        if _read(p) in ("Y", "1"):
            caps.append("nested-virt")
    if Path("/sys/fs/cgroup/cgroup.controllers").exists():
        caps.append("cgroup-v2")
    if Path("/proc/pressure/memory").exists():
        caps.append("psi")
    return caps


def detect() -> dict[str, Any]:
    mi = meminfo()
    ctrl = _read("/sys/fs/cgroup/cgroup.controllers")
    sched = {}
    for p in Path("/sys/block").glob("*/queue/scheduler"):
        m = re.search(r"\[(\S+)\]", _read(str(p)) or "")
        if m:
            sched[p.parent.parent.name] = m.group(1)
    return {
        "node": socket.gethostname(),
        "mem_total_mib": mi["MemTotal"],
        "swap_total_mib": mi["SwapTotal"],
        "threads": hw_threads(),
        "capabilities": capabilities(),
        "cgroup_controllers": ctrl.split() if ctrl else [],
        "thp": _read("/sys/kernel/mm/transparent_hugepage/enabled"),
        "zram": Path("/sys/block/zram0").exists(),
        "io_scheduler": sched,
    }


def psi_some_avg10(kind: str = "memory") -> float:
    try:
        line = open(f"/proc/pressure/{kind}", encoding="utf-8").readline()
        return float(re.search(r"avg10=([0-9.]+)", line).group(1))  # type: ignore[union-attr]
    except (OSError, AttributeError):
        return 0.0


# ---------------------------------------------------------------- config


def normalize(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """-> runtimes dict with floor_mib/ceiling_mib/static_mib/weight/priority/borrowable filled in (v2 files are converted)."""
    out: dict[str, dict[str, Any]] = {}
    if "runtimes" in cfg:
        for name, r in cfg["runtimes"].items():
            out[name] = {
                "weight": 1,
                "priority": 0,
                "borrowable": False,
                "floor_mib": 0,
                "static_mib": 0,
                **r,
            }
        return out
    for name, w in cfg["workloads"].items():
        r = {
            k: v
            for k, v in w.items()
            if k in ("psi_max", "max_concurrent", "observe", "priority", "cpu_threads", "adapter")
        }
        if w.get("mode", "fixed") == "fixed":
            r.update(floor_mib=int(w["mem_mib"]), static_mib=int(w["mem_mib"]))
        else:
            r.update(floor_mib=0, static_mib=0, ceiling_mib=int(w["mem_mib"]))
        if "cpu_threads" in w:
            r["cpu_floor"] = (
                int(w["cpu_threads"]) if w.get("mode", "fixed") == "fixed" else 0
            )
        out[name] = {"weight": 1, "priority": 0, "borrowable": False, **r}
    return out


def load(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        cfg = dict(json.load(fh))
    for name, r in normalize(cfg).items():
        if (
            int(r.get("floor_mib", 0)) < 0
            or int(r.get("static_mib", 0)) < 0
            or float(r.get("weight", 1)) <= 0
        ):
            raise SystemExit(f"{name}: floor/static must be >= 0 and weight > 0")
        if r.get("ceiling_mib") is not None and int(r["ceiling_mib"]) <= 0:
            raise SystemExit(f"{name}: ceiling_mib must be positive")
    return cfg


def init_config(mem_mib: int, threads: int, ci_job_mib: int = 8192) -> dict[str, Any]:
    """Starting point derived from the hardware. The floors are placeholders to be replaced by MEASURED values (`hostcap.py report` shows observed use);
    nothing here is a partition: everything above the floors is one shared pool."""
    reserve = max(4096, int(mem_mib * 0.12))
    return {
        "version": 3,
        "node": socket.gethostname(),
        "host_reserve_mib": reserve,
        "cpu_reserve_threads": max(2, threads // 5),
        "starve_s": STARVE_S,
        "runtimes": {
            "bam": {
                "floor_mib": int(mem_mib * 0.17),
                "borrowable": True,
                "weight": 4,
                "priority": 100,
                "observe": {"docker_prefix": ["sbam-", "bam-"]},
            },
            "cubesandbox": {
                "floor_mib": int(mem_mib * 0.13),
                "weight": 3,
                "priority": 80,
                "observe": {"proc_regex": "cubesandbox"},
            },
            "devvm": {
                "floor_mib": int(mem_mib * 0.19),
                "borrowable": True,
                "weight": 2,
                "priority": 50,
                "observe": {"proc_regex": "digishell-vm"},
            },
            "ci": {
                "floor_mib": 0,
                "ceiling_mib": max(ci_job_mib + 256, int(mem_mib * 0.16)),
                "weight": 1,
                "priority": 10,
                "preemptible": True,
                "max_lease_s": 3600,
                "psi_max": 10,
                "max_concurrent": max(1, int(mem_mib * 0.16) // (ci_job_mib + 256)),
                "observe": {"cgroup": "/sys/fs/cgroup/sbam.slice/sbam-ci.slice"},
            },
        },
    }


# ---------------------------------------------------------------- liveness


def unit_alive(unit: str) -> bool:
    if not unit:
        return False
    return (
        subprocess.run(
            ["systemctl", "is-active", "--quiet", unit], check=False
        ).returncode
        == 0
    )


class LedgerError(Exception):
    """The shared ledger cannot be trusted (corrupt file, lock wedged). Callers FAIL CLOSED: nothing is granted until an operator looks."""


def pid_start(pid: int) -> int:
    """Kernel start time (clock ticks since boot) of a pid, 0 if unknown: with the pid it identifies a process even after the number is reused."""
    try:
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return 0


def pid_alive(pid: int, start: int = 0) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    now = pid_start(pid)
    return not (
        start and now and now != start
    )  # the number was reused by another process: the owner is gone


def alive(row: dict[str, Any]) -> bool:
    if unit_alive(row.get("unit", "")) or pid_alive(
        int(row.get("pid", 0) or 0), int(row.get("pid_start", 0) or 0)
    ):
        return True
    return bool(
        time.time() - row.get("t", 0) < PENDING_S
    )  # young leases survive: the unit may not be visible yet


# ---------------------------------------------------------------- ledger


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


class Leases:
    """flock-guarded ledger: leases, waiting tickets, fair-queue clock. All mutation happens under the lock; every read reaps what is dead."""

    def __init__(self, directory: Path | None = None, readonly: bool = False) -> None:
        directory = (
            directory or LEASE_DIR
        )  # looked up at call time so tests and HOSTCAP_LEASE_DIR can redirect it
        self.readonly = readonly  # observation commands: never create, lock or rewrite anything
        self.lock = None
        self.reaped: list[str] = []
        self.path, self.qpath, self.mpath = (
            directory / "leases.json",
            directory / "queue.json",
            directory / "queue-meta.json",
        )
        self.spath = directory / "state.json"
        if readonly:
            return  # a missing or unwritable ledger reads as empty (nothing is leased)
        try:
            directory.mkdir(parents=True, exist_ok=True)
            fd = os.open(directory / "lock", os.O_RDWR | os.O_CREAT, 0o664)
            try:
                os.fchmod(fd, 0o664)  # several runtimes' users share the ledger through the directory's group
            except PermissionError:
                pass  # not our file: its owner already set the mode
            self.lock = os.fdopen(fd, "a+")  # held for the object's lifetime
        except OSError as exc:
            raise LedgerError(
                f"ledger directory {directory} is not usable ({exc.strerror}); it is created by the installer "
                "(tmpfiles: d /run/digibull/capacity 2775 root digibull-capacity): refusing (fail closed)"
            ) from exc

    def __enter__(self) -> "Leases":
        if self.lock is None:
            return self
        deadline = time.time() + LOCK_TIMEOUT_S
        while True:
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.time() > deadline:
                    raise LedgerError(
                        f"ledger lock held for more than {LOCK_TIMEOUT_S:.0f} s: refusing (fail closed)"
                    ) from None
                time.sleep(0.05)

    def __exit__(self, *a: object) -> None:
        if self.lock is not None:
            fcntl.flock(self.lock, fcntl.LOCK_UN)

    @staticmethod
    def _load(p: Path, default: Any) -> Any:
        try:
            text = p.read_text()
        except FileNotFoundError:
            return default
        except OSError as exc:
            raise LedgerError(f"cannot read {p}: {exc}") from exc
        try:
            obj = json.loads(text)
        except ValueError as exc:
            raise LedgerError(
                f"{p} is corrupt ({exc}); run `hostcap.py repair` after checking `systemctl list-units 'sbam-ci-vm-*'`"
            ) from exc
        if not isinstance(obj, type(default)):
            raise LedgerError(f"{p} has the wrong shape")
        return obj

    @staticmethod
    def _save(p: Path, obj: Any) -> None:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(obj))
        os.chmod(tmp, 0o664)
        os.replace(tmp, p)

    def state_ok(self) -> tuple[bool, str]:
        """A ledger may be trusted for admission only when it was initialised in THIS boot: /run is wiped at boot, so a ledger without a state marker (fresh
        directory, lost file) or with another boot's marker says nothing about what is running. Fail closed."""
        try:
            st = json.loads(self.spath.read_text())
        except FileNotFoundError:
            return False, "ledger not initialised (run `hostcap.py init-ledger`; the boot-time unit does this)"
        except (OSError, ValueError):
            return False, "ledger state marker unreadable or corrupt (run `hostcap.py init-ledger` after checking the running guests)"
        if not isinstance(st, dict) or st.get("boot_id") != boot_id() or not boot_id():
            return False, "ledger is from a previous boot or its boot id is unknown (run `hostcap.py init-ledger`)"
        return True, "ok"

    def init_state(self) -> str:
        """Idempotent. Same boot: keep the leases. Another boot or a corrupt marker: leases of the old boot are moved aside, never trusted."""
        ok, _ = self.state_ok()
        note = "kept"
        if not ok and self.spath.exists():
            stamp = time.strftime("%Y%m%dT%H%M%S")
            for p in (self.path, self.qpath, self.mpath):
                if p.exists():
                    os.replace(p, p.with_name(f"{p.name}.stale-{stamp}"))
            note = "stale ledger moved aside"
        if ok or not self.spath.exists() or note != "kept":
            self._save(self.spath, {"boot_id": boot_id(), "initialised": time.time(), "version": 3})
        return note

    def read(self) -> list[dict[str, Any]]:
        rows = self._load(self.path, [])
        live = [r for r in rows if alive(r)]
        # a child of a vanished parent guest is gone with it
        ids = {r["id"] for r in live}
        live = [r for r in live if not r.get("parent") or r["parent"] in ids]
        if len(live) != len(rows):
            self.reaped += [r["id"] for r in rows if r not in live]
            if not self.readonly:
                self.write(live)
        return list(live)

    def write(self, rows: list[dict[str, Any]]) -> None:
        self._save(self.path, rows)

    def tickets(self) -> list[dict[str, Any]]:
        rows = self._load(self.qpath, [])
        now = time.time()

        def ok(t: dict[str, Any]) -> bool:
            if t.get("pid"):
                return (
                    pid_alive(int(t["pid"]), int(t.get("pid_start", 0)))
                    and now - t.get("beat", t["t"]) < 120
                )
            return bool(now - t.get("beat", t["t"]) < float(t.get("ttl", TICKET_TTL_S)))

        live = [t for t in rows if ok(t)]
        if len(live) != len(rows):
            self.reaped += [f"ticket:{t['id']}" for t in rows if t not in live]
            if not self.readonly:
                self.write_tickets(live)
        return live

    def write_tickets(self, rows: list[dict[str, Any]]) -> None:
        self._save(self.qpath, rows)

    def meta(self) -> dict[str, Any]:
        return dict(self._load(self.mpath, {"v": 0.0, "last_fin": {}}))

    def write_meta(self, m: dict[str, Any]) -> None:
        self._save(self.mpath, m)


# ---------------------------------------------------------------- accounting


def host_leases(leases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [lease for lease in leases if not lease.get("parent")]


def reserved(cfg: dict[str, Any], leases: list[dict[str, Any]]) -> dict[str, int]:
    out = {n: int(r.get("static_mib", 0)) for n, r in normalize(cfg).items()}
    for lease in host_leases(leases):
        if lease["runtime"] in out:
            out[lease["runtime"]] += int(lease["mem_mib"])
    return out


def reserved_cpu(cfg: dict[str, Any], leases: list[dict[str, Any]]) -> dict[str, int]:
    out = {n: int(r.get("cpu_static", 0)) for n, r in normalize(cfg).items()}
    for lease in host_leases(leases):
        if lease["runtime"] in out:
            out[lease["runtime"]] += int(lease.get("cpus", 0))
    return out


def ledger_complete(cfg: dict[str, Any], leases: list[dict[str, Any]]) -> tuple[bool, str]:
    """A runtime whose adapter is adopted (`"adapter": true`) must appear in the ledger whenever it is running. If it is observed using memory but holds no
    lease and no static reservation, the ledger is incomplete: CI must not assume that memory is free."""
    for name, r in normalize(cfg).items():
        if not r.get("adapter") or int(r.get("static_mib", 0)):
            continue
        obs = observed(r.get("observe"), cheap=True)
        if obs and obs > 256 and not any(lease["runtime"] == name for lease in host_leases(leases)):
            return False, f"ledger incomplete: {name} uses {obs} MiB but holds no lease"
    return True, "ok"


def threads_of(cfg: dict[str, Any]) -> int:
    return int(cfg.get("cpu_threads", 0) or hw_threads())


def pool_mib(cfg: dict[str, Any]) -> int:
    return mem_total_mib() - int(cfg["host_reserve_mib"])


def protected(cfg: dict[str, Any], rt: str, res: dict[str, int]) -> int:
    """Memory nobody else may take from runtime `rt` right now: its reservations, topped up to its floor unless the floor is borrowable and unused."""
    r = normalize(cfg)[rt]
    floor = int(r.get("floor_mib", 0))
    if not r.get("borrowable"):
        return max(res[rt], floor)
    obs = observed(r.get("observe"), cheap=True)
    need = max(res[rt], int(obs * BORROW_MARGIN)) if obs is not None else floor
    return max(res[rt], min(floor, need))


def check(cfg: dict[str, Any]) -> tuple[bool, str]:
    rts = normalize(cfg)
    floors = sum(int(r.get("floor_mib", 0)) for r in rts.values())
    pool = pool_mib(cfg)
    if floors > pool:
        return (
            False,
            f"floors {floors} MiB exceed the pool {pool} MiB (physical {mem_total_mib()} - reserve {cfg['host_reserve_mib']})",
        )
    cpu_floor = sum(int(r.get("cpu_floor", 0)) for r in rts.values())
    if cpu_floor + int(cfg.get("cpu_reserve_threads", 0)) > threads_of(cfg):
        return (
            False,
            f"cpu floors {cpu_floor} + reserve {cfg.get('cpu_reserve_threads', 0)} exceed {threads_of(cfg)} hardware threads",
        )
    return (
        True,
        f"floors {floors} MiB fit the pool {pool} MiB ({pool - floors} MiB shared above all floors) on {mem_total_mib()} MiB physical",
    )


def fits(
    cfg: dict[str, Any],
    leases: list[dict[str, Any]],
    runtime: str,
    mem_mib: int,
    cpus: int = 0,
    parent: str = "",
    require: tuple[str, ...] = (),
    pressure: bool = True,
) -> tuple[bool, str]:
    rts = normalize(cfg)
    if runtime not in rts:
        return False, f"unknown runtime {runtime!r}"
    r = rts[runtime]
    ok, why = check(cfg)
    if not ok:
        return False, f"capacity config is inconsistent: {why}"
    mine = [lease for lease in leases if lease["runtime"] == runtime]
    if r.get("max_concurrent") and len(mine) >= int(r["max_concurrent"]):
        return (
            False,
            f"{runtime} concurrency: {len(mine)} >= max_concurrent {r['max_concurrent']}",
        )
    if (
        parent
    ):  # nested guest: capacity comes from the parent's inner memory, not from the host pool
        p = next((lease for lease in leases if lease["id"] == parent), None)
        if p is None:
            return False, f"parent lease {parent!r} is not live"
        used = sum(
            int(lease["mem_mib"]) for lease in leases if lease.get("parent") == parent
        )
        inner = int(p.get("inner_mib", p["mem_mib"]))
        if used + mem_mib > inner:
            return (
                False,
                f"parent {parent}: {used} MiB nested + {mem_mib} MiB > {inner} MiB inner capacity",
            )
        return True, "ok"
    res, cpu = reserved(cfg, leases), reserved_cpu(cfg, leases)
    ceil = r.get("ceiling_mib")
    if ceil is not None and res[runtime] + mem_mib > int(ceil):
        return (
            False,
            f"{runtime} memory ceiling: {res[runtime]} MiB + {mem_mib} MiB > {ceil} MiB",
        )
    pool = pool_mib(cfg)
    if sum(res.values()) + mem_mib > pool:
        return (
            False,
            f"pool: {sum(res.values())} MiB reserved + {mem_mib} MiB > {pool} MiB (physical {mem_total_mib()} - reserve {cfg['host_reserve_mib']})",
        )
    others = {n: protected(cfg, n, res) for n in rts if n != runtime}
    if sum(others.values()) + res[runtime] + mem_mib > pool:
        worst = max(others, key=lambda n: others[n])
        return (
            False,
            f"would eat into the protected floors of others ({sum(others.values())} MiB, largest {worst}): {runtime} {res[runtime]} + {mem_mib} MiB > {pool - sum(others.values())} MiB available to it",
        )
    if cpus:
        cap = int(threads_of(cfg) * float(cfg.get("cpu_overcommit", 1.0))) - int(
            cfg.get("cpu_reserve_threads", 0)
        )
        cpu_ceil = r.get("cpu_ceiling")
        if cpu_ceil is not None and cpu[runtime] + cpus > int(cpu_ceil):
            return (
                False,
                f"{runtime} cpu ceiling: {cpu[runtime]} + {cpus} > {cpu_ceil} threads",
            )
        if sum(cpu.values()) + cpus > cap:
            return (
                False,
                f"host cpu: {sum(cpu.values())} + {cpus} threads promised > {cap} schedulable",
            )
    if require:
        have = set(capabilities())
        missing = [c for c in require if c not in have]
        if missing:
            return False, f"node lacks capability {','.join(missing)}"
    if pressure:
        psi = psi_some_avg10()
        if "psi_max" in r and psi > float(r["psi_max"]):
            return False, f"memory pressure {psi:.1f}% > {r['psi_max']}% for {runtime}"
    return True, "ok"


# ---------------------------------------------------------------- fair queue


def ticket_size(t: dict[str, Any]) -> float:
    return float(t["mem_mib"]) + float(t.get("cpus", 0)) * 512.0


def enqueue(
    cfg: dict[str, Any], ls: Leases, tickets: list[dict[str, Any]], t: dict[str, Any]
) -> dict[str, Any]:
    """Stamp a NEW ticket with its WFQ start/finish tags; an existing ticket keeps its place."""
    for old in tickets:
        if old["id"] == t["id"]:
            old.update(
                beat=t["beat"],
                ttl=t.get("ttl", old.get("ttl")),
                pid=t.get("pid", old.get("pid")),
            )
            return old
    m = ls.meta()
    w = float(normalize(cfg)[t["runtime"]].get("weight", 1)) * float(t.get("weight", 1))
    start = max(float(m["v"]), float(m["last_fin"].get(t["runtime"], 0.0)))
    t["vstart"], t["vfin"] = start, start + ticket_size(t) / w
    m["last_fin"][t["runtime"]] = t["vfin"]
    ls.write_meta(m)
    tickets.append(t)
    return t


def order_key(
    cfg: dict[str, Any], t: dict[str, Any], now: float
) -> tuple[float, float]:
    return (t["vfin"] - (now - t["t"]) * float(cfg.get("aging_v", AGING_V)), t["t"])


def expiry(lease: dict[str, Any], now: float) -> float:
    e = float(lease.get("expires") or 0)
    return (
        e if e > now else now + 60.0
    )  # unknown or overdue: assume it ends soon but not now (conservative for the waiter)


def earliest_start(
    cfg: dict[str, Any], leases: list[dict[str, Any]], t: dict[str, Any], now: float
) -> float:
    """First time `t` would fit if every lease ends at its expiry estimate and nothing else is admitted (pool, ceilings, floors; no pressure)."""
    times = [now, *sorted(expiry(lease, now) for lease in host_leases(leases))]
    for at in times:
        rest = [lease for lease in leases if expiry(lease, now) > at]
        if fits(
            cfg,
            rest,
            t["runtime"],
            int(t["mem_mib"]),
            int(t.get("cpus", 0)),
            t.get("parent", ""),
            pressure=False,
        )[0]:
            return at
    return float("inf")


def may_go(
    cfg: dict[str, Any],
    leases: list[dict[str, Any]],
    tickets: list[dict[str, Any]],
    me: dict[str, Any],
    now: float,
) -> tuple[bool, str]:
    ok, why = fits(
        cfg,
        leases,
        me["runtime"],
        int(me["mem_mib"]),
        int(me.get("cpus", 0)),
        me.get("parent", ""),
        tuple(me.get("require", ())),
    )
    if not ok:
        return False, why
    for t in sorted(tickets, key=lambda x: order_key(cfg, x, now)):
        if t["id"] == me["id"]:
            return True, "ok"
        tfit = fits(
            cfg,
            leases,
            t["runtime"],
            int(t["mem_mib"]),
            int(t.get("cpus", 0)),
            t.get("parent", ""),
            tuple(t.get("require", ())),
        )[0]
        if tfit:
            ordered = sorted(tickets, key=lambda x: order_key(cfg, x, now))
            prefix = ordered[: ordered.index(t) + 1]
            if may_go(cfg, leases, prefix, t, now)[
                0
            ]:  # it really goes first; a request that fits but is itself held back by backfill rules blocks nobody
                return (
                    False,
                    f"queued behind {t['id']} ({t['runtime']}, fair-queue head)",
                )
            continue
        if now - t["t"] > float(cfg.get("starve_s", STARVE_S)):
            return (
                False,
                f"{t['id']} has waited over {float(cfg.get('starve_s', STARVE_S)):.0f} s for room: no backfill past it",
            )
        # conservative backfill: `me` may start now only if no earlier waiting request starts later because of it
        mine = {
            "workload": me["runtime"],
            "runtime": me["runtime"],
            "id": "__candidate__",
            "mem_mib": me["mem_mib"],
            "cpus": me.get("cpus", 0),
            "t": now,
            "expires": now + float(me.get("lease_ttl", DEFAULT_TTL_S)),
            "parent": me.get("parent", ""),
        }
        if earliest_start(cfg, [*leases, mine], t, now) > earliest_start(
            cfg, leases, t, now
        ):
            return False, f"would delay {t['id']} ({t['runtime']}): backfill refused"
    return True, "ok"


def _acquire(
    cfg: dict[str, Any],
    d: Leases | None,
    runtime: str,
    mem: int,
    ident: str,
    cpus: int = 0,
    unit: str = "",
    pid: int = 0,
    wait_s: float = 0.0,
    poll_s: float = 2.0,
    ttl: float = DEFAULT_TTL_S,
    parent: str = "",
    require: tuple[str, ...] = (),
    queue: bool = False,
    ticket: str = "",
    weight: float = 1.0,
    inner_mib: int = 0,
    observe: bool = False,
) -> tuple[bool, str]:
    """Atomic check + reserve. wait_s > 0: block in the queue (ticket owned by this pid). queue=True: never block, the ticket persists (see module doc)."""
    if require and not observe and not set(require) <= set(capabilities()):
        return (
            False,
            f"node lacks capability {','.join(sorted(set(require) - set(capabilities())))}",
        )
    start = time.time()
    tid = ticket or ident
    why = "no capacity"
    rt_cfg = normalize(cfg).get(runtime, {})
    cap_s = float(rt_cfg.get("max_lease_s", cfg.get("max_lease_s", MAX_LEASE_S)))
    ttl = min(
        ttl, cap_s
    )  # a lease may not promise to run longer than the runtime's maximum: this bounds how long others can wait for it
    while True:
        with d or Leases() as ls:
            leases, tickets = ls.read(), ls.tickets()
            now = time.time()
            if not observe:
                for ready, why_not in (ls.state_ok(), ledger_complete(cfg, leases)):
                    if not ready:
                        return False, f"ledger not trustworthy: {why_not}"
            queued = (wait_s > 0 or queue) and not observe
            me: dict[str, Any] = {
                "id": tid,
                "runtime": runtime,
                "mem_mib": mem,
                "cpus": cpus,
                "t": now,
                "beat": now,
                "weight": weight,
                "lease_ttl": ttl,
                "ttl": TICKET_TTL_S,
                "parent": parent,
                "require": list(require),
            }
            if wait_s > 0:
                me["pid"], me["pid_start"] = os.getpid(), pid_start(os.getpid())
            if queued:
                me = enqueue(cfg, ls, tickets, me)
                ok, why = may_go(cfg, leases, tickets, me, now)
            else:
                ok, why = fits(cfg, leases, runtime, mem, cpus, parent, require)
            if observe and not ok:  # observe-only adapter: record the reality, never refuse
                why, ok = f"observe-only: a real admission would refuse ({why})", True
            if ok:
                if queued:
                    m = ls.meta()
                    m["v"] = max(float(m["v"]), float(me["vstart"]))
                    ls.write_meta(m)
                    tickets = [t for t in tickets if t["id"] != tid]
                    ls.write_tickets(tickets)
                lease = {
                    "runtime": runtime,
                    "workload": runtime,
                    "id": ident,
                    "mem_mib": mem,
                    "cpus": cpus,
                    "unit": unit,
                    "pid": pid,
                    "pid_start": pid_start(pid) if pid else 0,
                    "t": now,
                    "expires": now + ttl,
                    "preemptible": bool(rt_cfg.get("preemptible", False)),
                }
                if parent:
                    lease["parent"] = parent
                if inner_mib:
                    lease["inner_mib"] = inner_mib
                if observe:
                    lease["observe_only"] = True
                ls.write(
                    [lease0 for lease0 in leases if lease0["id"] != ident] + [lease]
                )
                note = f" [{why}]" if observe and why != "ok" else ""
                return True, f"lease {ident} {mem} MiB {cpus} cpu for {runtime}{note}"
            if queued:
                if wait_s > 0 and now - start >= wait_s:
                    ls.write_tickets([t for t in tickets if t["id"] != tid])
                else:
                    ls.write_tickets(tickets)
                    pos = (
                        sorted(tickets, key=lambda x: order_key(cfg, x, now)).index(me)
                        + 1
                    )
                    why = f"{why} [queue position {pos} of {len(tickets)}]"
        if wait_s <= 0 or time.time() - start >= wait_s:
            return False, why
        time.sleep(poll_s)



def acquire(*args: Any, observe: bool = False, **kw: Any) -> tuple[bool, str]:
    """As _acquire. observe=True is the adapter mode for runtimes not yet governed (stage S1): the lease is recorded so everyone else's admission sees
    it, but it is never refused, queued or delayed, and a broken ledger never blocks the workload (fail OPEN for observers, fail CLOSED for CI)."""
    try:
        return _acquire(*args, observe=observe, **kw)
    except LedgerError as exc:
        if observe:
            return True, f"observe-only: not recorded, ledger unusable ({exc})"
        raise


# ---------------------------------------------------------------- reporting


def observed(spec: dict[str, Any] | None, cheap: bool = False) -> int | None:
    if not spec:
        return None
    try:
        if "cgroup" in spec:
            return int(Path(spec["cgroup"], "memory.current").read_text()) // 2**20
        if "proc_regex" in spec:
            rx, total = re.compile(spec["proc_regex"]), 0
            for pid in filter(str.isdigit, os.listdir("/proc")):
                try:
                    cmd = (
                        Path(f"/proc/{pid}/cmdline")
                        .read_bytes()
                        .replace(b"\0", b" ")
                        .decode(errors="replace")
                    )
                    if rx.search(cmd):
                        total += int(re.search(r"VmRSS:\s+(\d+)", Path(f"/proc/{pid}/status").read_text()).group(1)) // 1024  # type: ignore[union-attr]
                except (OSError, AttributeError):
                    continue
            return total
        if "docker_prefix" in spec and not cheap:
            out = subprocess.run(
                [
                    "docker",
                    "stats",
                    "--no-stream",
                    "--format",
                    "{{.Name}} {{.MemUsage}}",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            ).stdout
            ftotal = 0.0
            for line in out.splitlines():
                name, _, rest = line.partition(" ")
                if any(name.startswith(p) for p in spec["docker_prefix"]):
                    m = re.match(r"([0-9.]+)(B|KiB|MiB|GiB)", rest)
                    if m:
                        ftotal += (
                            float(m.group(1))
                            * {
                                "B": 1 / 2**20,
                                "KiB": 1 / 1024,
                                "MiB": 1,
                                "GiB": 1024,
                            }[m.group(2)]
                        )
            return int(ftotal)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def report(cfg: dict[str, Any]) -> dict[str, Any]:
    with Leases(readonly=True) as ls:
        leases, tk = ls.read(), ls.tickets()
        health = ls.state_ok()
    complete = ledger_complete(cfg, leases)
    res, cpu, mi = reserved(cfg, leases), reserved_cpu(cfg, leases), meminfo()
    rows = {}
    for n, r in normalize(cfg).items():
        rows[n] = {
            "floor_mib": int(r.get("floor_mib", 0)),
            "ceiling_mib": r.get("ceiling_mib"),
            "borrowable": bool(r.get("borrowable")),
            "weight": r.get("weight"),
            "priority": r.get("priority"),
            "reserved_mib": res[n],
            "reserved_cpu": cpu[n],
            "protected_mib": protected(cfg, n, res),
            "observed_mib": observed(r.get("observe")),
        }
    return {
        "node": cfg.get("node", socket.gethostname()),
        "physical_mib": mem_total_mib(),
        "pool_mib": pool_mib(cfg),
        "threads": threads_of(cfg),
        "host_reserve_mib": cfg["host_reserve_mib"],
        "reserved_total_mib": sum(res.values()),
        "mem_available_mib": mi["MemAvailable"],
        "swap_used_mib": mi["SwapTotal"] - mi["SwapFree"],
        "psi_memory_some_avg10": psi_some_avg10(),
        "psi_io_some_avg10": psi_some_avg10("io"),
        "psi_cpu_some_avg10": psi_some_avg10("cpu"),
        "capabilities": capabilities(),
        "ledger": {
            "trusted_for_admission": health[0] and complete[0],
            "state": health[1],
            "completeness": complete[1],
        },
        "runtimes": rows,
        "leases": leases,
        "queue": tk,
    }


def reclaim_plan(
    cfg: dict[str, Any],
    leases: list[dict[str, Any]],
    runtime: str,
    mem: int,
    cpus: int = 0,
) -> list[dict[str, Any]] | None:
    """Smallest set of PREEMPTIBLE leases (lowest priority first, newest first = least work lost) whose release lets the request fit. [] = fits already;
    None = even stopping every preemptible lease would not make room. Only leases of runtimes marked `preemptible` are ever candidates.
    """
    rts = normalize(cfg)
    if fits(cfg, leases, runtime, mem, cpus, pressure=False)[0]:
        return []
    cands = [
        lease
        for lease in host_leases(leases)
        if lease.get("preemptible") and lease["runtime"] != runtime
    ]
    cands.sort(
        key=lambda lease: (
            int(rts.get(lease["runtime"], {}).get("priority", 0)),
            -float(lease.get("t", 0)),
        )
    )
    chosen: list[dict[str, Any]] = []
    rest = list(leases)
    for lease in cands:
        chosen.append(lease)
        rest = [
            x for x in rest if x["id"] != lease["id"] and x.get("parent") != lease["id"]
        ]
        if fits(cfg, rest, runtime, mem, cpus, pressure=False)[0]:
            return chosen
    return None


def execute_reclaim(ls: Leases, chosen: list[dict[str, Any]]) -> list[str]:
    """Stop the units of the chosen leases (root only) and drop the leases. Returns what was stopped."""
    if os.geteuid() != 0:
        raise SystemExit("reclaim --execute needs root")
    done = []
    for lease in chosen:
        if lease.get("unit"):
            subprocess.run(
                ["systemctl", "stop", lease["unit"]], check=False, timeout=120
            )
            done.append(lease["id"])
    ids = set(done)
    ls.write(
        [x for x in ls.read() if x["id"] not in ids and x.get("parent") not in ids]
    )
    return done


def emergency(cfg: dict[str, Any], ls: Leases, execute: bool) -> dict[str, Any]:
    """Production must not wait indefinitely for batch work. Policy (cfg.emergency): a request of a NON-preemptible runtime that has queued longer than
    reclaim_after_s, or memory pressure above psi_critical, makes the preemptible leases that block it stoppable (the batch job fails and is re-run: GitHub
    keeps the job). Dry run unless execute. Meant to run from a timer; never touches a lease of a non-preemptible runtime.
    """
    pol = {"reclaim_after_s": 120.0, "psi_critical": 40.0, **cfg.get("emergency", {})}
    rts = normalize(cfg)
    leases, now = ls.read(), time.time()
    out: dict[str, Any] = {"actions": [], "psi": psi_some_avg10()}
    chosen_all: list[dict[str, Any]] = []
    for t in ls.tickets():
        if rts.get(t["runtime"], {}).get("preemptible"):
            continue
        if now - t["t"] > float(pol["reclaim_after_s"]):
            plan = reclaim_plan(
                cfg, leases, t["runtime"], int(t["mem_mib"]), int(t.get("cpus", 0))
            )
            if plan == []:  # it fits now: the queue will grant it on its own
                continue
            out["actions"].append(
                {
                    "reason": f"{t['id']} waited {now - t['t']:.0f} s",
                    "plan": [x["id"] for x in plan] if plan is not None else None,
                }
            )
            chosen_all += plan or []
    if out["psi"] > float(pol["psi_critical"]):
        victims = sorted(
            (x for x in host_leases(leases) if x.get("preemptible")),
            key=lambda x: (int(rts[x["runtime"]].get("priority", 0)), -float(x["t"])),
        )
        if victims:
            out["actions"].append(
                {
                    "reason": f"memory pressure {out['psi']:.0f}% > {pol['psi_critical']}%",
                    "plan": [victims[0]["id"]],
                }
            )
            chosen_all.append(victims[0])
    uniq = {x["id"]: x for x in chosen_all}
    out["executed"] = (
        execute_reclaim(ls, list(uniq.values())) if execute and uniq else []
    )
    return out


def shadow(cfg: dict[str, Any], leases: list[dict[str, Any]]) -> dict[str, Any]:
    """Shadow accounting: compare what each runtime DECLARES (static + leases) with what it actually uses. Read-only; the way to adopt the governor for a live
    runtime is to run shadow until declared and observed agree, then let the runtime acquire for real.
    """
    res = reserved(cfg, leases)
    rows: dict[str, dict[str, Any]] = {}
    for n, r in normalize(cfg).items():
        obs = observed(r.get("observe"))
        flag = "no observation"
        if obs is not None:
            flag = "ok"
            if obs > res[n] * 1.10 + 256:
                flag = "UNDER-DECLARED: uses more than it reserved (others could be over-promised)"
            elif res[n] and obs < res[n] * 0.5:
                flag = "over-declared: reserved memory is mostly idle (lendable if the floor is borrowable)"
        rows[n] = {"declared_mib": res[n], "observed_mib": obs, "verdict": flag}
    return {
        "runtimes": rows,
        "any_under_declared": any(
            str(v["verdict"]).startswith("UNDER") for v in rows.values()
        ),
    }


def main(argv: list[str]) -> int:
    try:
        return _main(argv)
    except LedgerError as exc:
        print(f"ledger error: {exc}", file=sys.stderr)
        print(f"ledger error: {exc}")
        return 5


def _main(argv: list[str]) -> int:  # noqa: C901
    tail: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, tail = argv[:i], argv[i + 1 :]
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "cmd",
        choices=[
            "repair",
            "init-ledger",
            "reclaim",
            "emergency",
            "shadow",
            "detect",
            "init",
            "check",
            "fits",
            "acquire",
            "lease",
            "bind",
            "release",
            "cancel",
            "run",
            "leases",
            "queue",
            "report",
            "reconcile",
        ],
    )
    ap.add_argument("runtime", nargs="?")
    ap.add_argument("mem_mib", nargs="?", type=int)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--id", default="")
    ap.add_argument("--ticket", default="")
    ap.add_argument("--unit", default="")
    ap.add_argument("--pid", type=int, default=0)
    ap.add_argument("--cpus", type=int, default=0)
    ap.add_argument("--ttl", type=float, default=DEFAULT_TTL_S)
    ap.add_argument("--parent", default="")
    ap.add_argument("--inner-mib", type=int, default=0)
    ap.add_argument("--weight", type=float, default=1.0)
    ap.add_argument("--require", default="")
    ap.add_argument("--wait", type=float, default=0.0)
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--queue", action="store_true")
    ap.add_argument("--auto", action="store_true", help="init-ledger from the timer: never overrides an operator hold, a corrupt or foreign state")
    ap.add_argument("--observe", action="store_true", help="adapter mode: record the lease, never refuse or wait (S1)")
    ap.add_argument("--out", default="")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--ci-job-mib", type=int, default=8192)
    a = ap.parse_args(argv)
    req = tuple(x for x in a.require.split(",") if x)
    if a.cmd == "detect":
        print(json.dumps(detect(), indent=1))
        return 0
    if a.cmd == "init":
        text = (
            json.dumps(
                init_config(mem_total_mib(), hw_threads(), a.ci_job_mib), indent=2
            )
            + "\n"
        )
        if not a.out:
            print(text, end="")
        elif Path(a.out).exists() and not a.force:
            sys.exit(f"{a.out} exists (use --force)")
        else:
            Path(a.out).write_text(text)
        return 0
    if a.cmd in ("leases", "queue", "reconcile"):
        with Leases(readonly=a.cmd != "reconcile") as ls:
            rows, tk = ls.read(), ls.tickets()
            if a.cmd == "reconcile":
                print(
                    json.dumps(
                        {"reaped": ls.reaped, "leases": len(rows), "tickets": len(tk)}
                    )
                )
            else:
                print(json.dumps(rows if a.cmd == "leases" else tk, indent=1))
        return 0
    if a.cmd in ("release", "cancel", "bind"):
        ident = a.runtime or a.id
        with Leases() as ls:
            if a.cmd == "cancel":
                ls.write_tickets([t for t in ls.tickets() if t["id"] != ident])
            else:
                rows = ls.read()
                if a.cmd == "release":
                    ls.write(
                        [
                            r
                            for r in rows
                            if r["id"] != ident and r.get("parent") != ident
                        ]
                    )
                else:
                    if not any(r["id"] == ident for r in rows):
                        sys.exit(f"no lease {ident}")
                    for r in rows:
                        if r["id"] == ident:
                            r.update(
                                unit=a.unit or r.get("unit", ""),
                                pid=a.pid or r.get("pid", 0),
                                pid_start=(
                                    pid_start(a.pid) if a.pid else r.get("pid_start", 0)
                                ),
                            )
                    ls.write(rows)
        print(f"{a.cmd} {ident}")
        return 0
    if a.cmd == "init-ledger":
        hold = LEASE_DIR / "needs-operator"
        if a.auto and hold.exists():
            print("operator hold present (after `repair`): not initialising automatically; run `hostcap.py init-ledger` once the guests are checked")
            return 0
        with Leases() as ls:
            if a.auto and ls.spath.exists() and not ls.state_ok()[0]:
                print("ledger state exists but is corrupt or from another boot: not initialising automatically; run `hostcap.py init-ledger`")
                return 0
            note = ls.init_state()
        if not a.auto:
            hold.unlink(missing_ok=True)
        print(f"ledger initialised for boot {boot_id()[:8]} ({note})")
        return 0
    if a.cmd == "repair":
        d = LEASE_DIR
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%S")
        for name in ("leases.json", "queue.json", "queue-meta.json", "state.json"):
            if (d / name).exists():
                os.replace(d / name, d / f"{name}.corrupt-{stamp}")
        (d / "needs-operator").write_text(stamp + "\n")
        print(
            f"ledger moved aside as *.corrupt-{stamp}; governed admissions (CI) stay REFUSED until `hostcap.py init-ledger` is run after the running guests are checked"
        )
        return 0
    try:
        cfg = load(a.config)
    except (OSError, ValueError, KeyError) as exc:
        # a missing or unreadable capacity config must never read as "no constraints": governed requests are refused, observers are never blocked
        msg = f"capacity config {a.config} unusable ({type(exc).__name__}: {exc})"
        if a.observe:
            print(f"observe-only: not recorded, {msg}")
            return 0
        print(f"ledger error: {msg}: refusing (fail closed)")
        return 5
    if a.cmd == "shadow":
        with Leases(readonly=True) as ls:
            res = shadow(cfg, ls.read())
        print(json.dumps(res, indent=1))
        return 1 if (a.strict and res["any_under_declared"]) else 0
    if a.cmd == "emergency":
        with Leases() as ls:
            print(json.dumps(emergency(cfg, ls, a.execute), indent=1))
        return 0
    if a.cmd == "reclaim":
        if not a.runtime or a.mem_mib is None:
            sys.exit("runtime and mem_mib required")
        with Leases() as ls:
            plan = reclaim_plan(cfg, ls.read(), a.runtime, a.mem_mib, a.cpus)
            now = time.time()
            body = {
                "fits_now": plan == [],
                "feasible": plan is not None,
                "would_stop": [
                    {
                        "id": x["id"],
                        "runtime": x["runtime"],
                        "unit": x.get("unit"),
                        "mem_mib": x["mem_mib"],
                        "age_s": round(now - x["t"]),
                        "est_remaining_s": round(
                            max(0.0, float(x.get("expires", now)) - now)
                        ),
                    }
                    for x in (plan or [])
                ],
            }
            if a.execute and plan:
                body["stopped"] = execute_reclaim(ls, plan)
        print(json.dumps(body, indent=1))
        return 0 if plan is not None else 3
    if a.cmd == "check":
        ok, why = check(cfg)
        print(("OK: " if ok else "FAIL: ") + why)
        return 0 if ok else 1
    if a.cmd == "report":
        print(json.dumps(report(cfg), indent=1))
        return 0
    if not a.runtime or a.mem_mib is None:
        sys.exit("runtime and mem_mib required")
    if a.cmd == "fits":
        with Leases(readonly=True) as ls:
            ok, why = fits(cfg, ls.read(), a.runtime, a.mem_mib, a.cpus, a.parent, req)
        print(why)
        return 0 if ok else (4 if why.startswith("node lacks") else 3)
    if a.cmd == "run":
        ident = a.id or f"run-{os.getpid()}"
        ok, why = acquire(
            cfg,
            None,
            a.runtime,
            a.mem_mib,
            ident,
            a.cpus,
            pid=os.getpid(),
            wait_s=a.wait,
            ttl=a.ttl,
            parent=a.parent,
            require=req,
            weight=a.weight,
            observe=a.observe,
        )
        if not ok:
            print(why, file=sys.stderr)
            return 4 if why.startswith("node lacks") else 3
        try:
            return subprocess.run(tail, check=False).returncode
        finally:
            try:
                with Leases() as ls:
                    ls.write([r for r in ls.read() if r["id"] != ident])
            except LedgerError:
                if not a.observe:
                    raise  # an observer's exit code is the workload's; a governed run fails closed
    if not a.id:
        sys.exit("--id required")
    ok, why = acquire(
        cfg,
        None,
        a.runtime,
        a.mem_mib,
        a.id,
        a.cpus,
        a.unit,
        a.pid,
        a.wait,
        ttl=a.ttl,
        parent=a.parent,
        require=req,
        queue=a.queue,
        ticket=a.ticket,
        weight=a.weight,
        inner_mib=a.inner_mib,
        observe=a.observe,
    )
    print(why)
    return 0 if ok else (4 if why.startswith("node lacks") else 3)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
