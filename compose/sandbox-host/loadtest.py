#!/usr/bin/env python3
"""Load, lifecycle and failure checks for the shared CubeSandbox host, run from any client with the SDK.

  loadtest.py ramp   [--bam N] [--dev N]      concurrent CPU-bound jobs across principals + a latency canary
  loadtest.py cancel                          kill mid-exec; the slot and the VM must go
  loadtest.py ttl                             a short TTL must reap the VM and free the slot
  loadtest.py exhaust                         memory / process / disk exhaustion inside one VM; the host and
                                              a neighbour VM must be unaffected

Environment: CUBE_GW (http://host:23000), CUBE_GW_PROXY_PORT, CUBE_HOST_IP, CUBE_TEMPLATE_ALIAS, and token FILES
CUBE_TOKEN_BAM, CUBE_TOKEN_DEV_A, CUBE_TOKEN_DEV_B (contents are never printed). Exit 0 only if every check holds.
Optional QEMU_PID: sample that process' CPU and RSS while the ramp runs.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import statistics
import sys
import threading
import time
import warnings

import cubesandbox as cs

warnings.filterwarnings("ignore")
ALIAS = os.environ["CUBE_TEMPLATE_ALIAS"]
WORK = int(os.environ.get("LOAD_WORK_M", "40"))
HOST = os.environ["CUBE_HOST_IP"]


def cfg(who: str) -> cs.Config:
    tok = open(os.environ[f"CUBE_TOKEN_{who}"], encoding="utf-8").read().strip()
    return cs.Config(
        api_url=os.environ["CUBE_GW"],
        api_key=tok,
        proxy_node_ip=HOST,
        proxy_port=int(os.environ.get("CUBE_GW_PROXY_PORT", "23080")),
    )


# Fixed work, not fixed time: the wall time of this is what contention stretches. %d = millions of loop steps.
BURN = "python -c \"s=0\nfor i in range(%d*1000000): s+=i*i\""


def burn(who: str, work: int, ttl: int = 300) -> dict[str, float | str]:
    t0 = time.monotonic()
    try:
        box = cs.Sandbox.create(ALIAS, timeout=ttl, config=cfg(who))
    except Exception as exc:  # a quota refusal is an answer, not a crash
        return {"who": who, "error": str(exc)[:80]}
    created = time.monotonic() - t0
    try:
        t1 = time.monotonic()
        r = box.commands.run(BURN % work, user="sbam", timeout=240)
        return {"who": who, "create_s": created, "job_s": time.monotonic() - t1, "exit": r.exit_code}
    finally:
        box.kill()


def sample_qemu(stop: threading.Event, pid: int, out: list[tuple[float, int]]) -> None:
    hz = os.sysconf("SC_CLK_TCK")
    prev = None
    while not stop.is_set():
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            f = fh.read().rsplit(")", 1)[1].split()
        ticks = int(f[11]) + int(f[12])
        rss = int(f[21]) * os.sysconf("SC_PAGE_SIZE") // (1 << 20)
        now = time.monotonic()
        if prev:
            out.append(((ticks - prev[0]) / hz / (now - prev[1]) * 100, rss))
        prev = (ticks, now)
        time.sleep(1)


def live(who: str) -> int:
    return len(cs.Sandbox.list(config=cfg(who)))


def ramp(bam: int, dev: int) -> int:
    pid = int(os.environ.get("QEMU_PID", "0"))
    stop, samples = threading.Event(), []
    if pid:
        threading.Thread(target=sample_qemu, args=(stop, pid, samples), daemon=True).start()
    solo = burn("BAM", WORK)  # the baseline the loaded runs are compared with
    print(f"solo baseline: {float(solo['job_s']):.1f}s for {WORK}M steps")
    jobs = [("BAM", WORK)] * bam + [("DEV_A", WORK)] * dev + [("DEV_B", WORK)] * dev
    canary: list[float] = []
    canary_error: list[str] = []

    def watch() -> None:  # BAM's own latency while the others are loaded
        time.sleep(8)
        t = time.monotonic()
        canary_error.clear()
        try:
            b = cs.Sandbox.create(ALIAS, timeout=60, config=cfg("BAM"))
        except Exception as exc:  # BAM refused while others run: exactly what the reserve must prevent
            canary_error.append(str(exc)[:90])
            return
        b.commands.run("true", user="sbam")
        canary.append(time.monotonic() - t)
        b.kill()

    w = threading.Thread(target=watch)
    w.start()
    with cf.ThreadPoolExecutor(len(jobs)) as pool:
        results = list(pool.map(lambda j: burn(*j), jobs))
    w.join()
    stop.set()
    ok = [r for r in results if "error" not in r]
    refused = [r for r in results if "error" in r]
    print(f"submitted {len(jobs)}: ran {len(ok)}, refused {len(refused)} (quota/capacity answers)")
    if ok:
        c = [float(r["create_s"]) for r in ok]
        j = [float(r["job_s"]) for r in ok]
        print(f"create_s  median {statistics.median(c):.2f}  max {max(c):.2f}")
        print(f"job_s     median {statistics.median(j):.1f}  max {max(j):.1f}  slowdown x{statistics.median(j) / float(solo['job_s']):.2f}")
    if canary:
        print(f"BAM canary under load: create+exec {canary[0]:.2f}s")
    if canary_error:
        print("BAM canary REFUSED under load:", canary_error[0])
    if samples:
        print(
            f"qemu cpu% peak {max(s[0] for s in samples):.0f} mean {statistics.mean(s[0] for s in samples):.0f}"
            f"  rss MiB peak {max(s[1] for s in samples)}"
        )
    bad = [r for r in ok if r["exit"] != 0]
    left = sum(live(w) for w in ("BAM", "DEV_A", "DEV_B"))
    print("failed jobs:", len(bad), "| sandboxes left alive:", left)
    return 0 if not bad and left == 0 and canary else 1


def cancel() -> int:
    box = cs.Sandbox.create(ALIAS, timeout=120, config=cfg("DEV_A"))
    before = live("DEV_A")
    t = threading.Thread(
        target=lambda: _quiet(lambda: box.commands.run(BURN % 60, user="sbam", timeout=90)), daemon=True
    )
    t.start()
    time.sleep(3)
    box.kill()
    time.sleep(1)
    after = live("DEV_A")
    print(f"live before kill {before}, after {after}")
    again = cs.Sandbox.create(ALIAS, timeout=30, config=cfg("DEV_A"))  # the slot is reusable at once
    again.kill()
    return 0 if before == 1 and after == 0 else 1


def _quiet(fn) -> None:  # type: ignore[no-untyped-def]
    try:
        fn()
    except Exception:
        pass


def ttl() -> int:
    box = cs.Sandbox.create(ALIAS, timeout=15, config=cfg("DEV_A"))
    sid = box.sandbox_id
    print("created with ttl 15s; live:", live("DEV_A"))
    time.sleep(20)
    gone = live("DEV_A") == 0
    print("after expiry live == 0:", gone)
    try:
        box.commands.run("true", user="sbam", timeout=5)
        print("sandbox still answers after expiry: FAIL")
        return 1
    except Exception:
        print("sandbox unreachable after expiry")
    _ = sid
    return 0 if gone else 1


EXHAUST = {
    "memory (2 GiB in a 1 GiB VM)": "python -c \"x=bytearray(2*1024**3); print(len(x))\"",
    "processes (fork bomb, bounded)": "python -c \"import os,time\nfor _ in range(3000):\n try:\n  if os.fork()==0: time.sleep(5); os._exit(0)\n except OSError: print('fork refused'); break\"",
    "disk (fill /work)": "python -c \"f=open('/work/fill','wb')\ntry:\n  while True: f.write(b'x'*1048576)\nexcept OSError as e: print('disk full', e.errno)\"",
}


def exhaust() -> int:
    neighbour = cs.Sandbox.create(ALIAS, timeout=300, config=cfg("DEV_B"))
    neighbour.commands.run("echo alive > /work/n", user="sbam")
    fails = 0
    for name, cmd in EXHAUST.items():
        box = cs.Sandbox.create(ALIAS, timeout=120, config=cfg("DEV_A"))
        t = time.monotonic()
        try:
            r = box.commands.run(cmd, user="sbam", timeout=90)
            res = f"exit {r.exit_code}"
        except Exception as exc:
            res = f"ended: {type(exc).__name__}"
        print(f"{name}: {res} in {time.monotonic() - t:.1f}s")
        box.kill()
        ok = neighbour.commands.run("cat /work/n", user="sbam", timeout=20).stdout.strip() == "alive"
        print("   neighbour unaffected:", ok)
        fails += not ok
    neighbour.kill()
    after = cs.Sandbox.create(ALIAS, timeout=30, config=cfg("DEV_A"))  # the host still serves new VMs
    after.commands.run("true", user="sbam")
    after.kill()
    print("host serves a new VM afterwards: True")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("check", choices=["ramp", "cancel", "ttl", "exhaust"])
    ap.add_argument("--bam", type=int, default=4)
    ap.add_argument("--dev", type=int, default=2)
    a = ap.parse_args()
    return {"ramp": lambda: ramp(a.bam, a.dev), "cancel": cancel, "ttl": ttl, "exhaust": exhaust}[a.check]()


if __name__ == "__main__":
    sys.exit(main())
