#!/usr/bin/env python3
"""Host egress collector (WG-14, #762): one `EgressEvent` JSON line per attempt.

Joins three inputs and writes the file `SANDBOX_EGRESS_LOG_PATH` points at (the worker only reads it):

  * CubeEgress `access.jsonl` (HTTP and HTTPS only): source L7_PROXY, authoritative. It names the VM by
    IP, so the VM address map turns an IP into a vm_id;
  * the VM address map, JSON: {"<vm_id>": "<ip>"} or {"<vm_id>": {"ip": "<ip>", "mode": "<SandboxMode>"}};
  * optional tap capture, JSONL of {vm_id, at, dst_host, dst_port, verdict?, reason?}: source HOST_TAP.

Rules (ADR 0023, decision 8):
  * a failure is never turned into "nothing attempted": an unreadable input aborts with exit 2 and
    leaves the old output untouched; a line that cannot be read is counted and makes the exit code 2
    (the output is still written);
  * an IP no VM owns is skipped and counted; so is an IP two VMs claim (we cannot tell whose it is);
  * a VM whose mode is not CUBESANDBOX (local-docker) gets no lines, and the worker never certifies
    it either way.

Stdlib only: it runs on the sandbox host, outside the SBAM image.
# ponytail: the access.jsonl keys in FIELDS are a documented guess (the repo holds no sample line);
# check them against a real line on a KVM host (WG14-T01..T03) and edit FIELDS, nothing else depends on them.
"""

import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FIELDS = {
    "at": ("time", "ts", "timestamp", "at"),  # "at": the tap list's own key
    "ip": ("src_ip", "client_ip", "src"),
    "host": ("host", "dst_host", "domain"),
    "port": ("port", "dst_port"),
    "verdict": ("action", "verdict", "decision"),
    "reason": ("reason",),
}
ALLOW = {"allow", "allowed", "pass", "passed", "accept", "accepted"}
BLOCK = {"block", "blocked", "deny", "denied", "drop", "dropped", "reject", "rejected"}
CERTIFYING_MODE = (
    "CUBESANDBOX"  # SandboxMode.CUBESANDBOX; the other mode is LOCAL_DOCKER_NONCERT
)


def _pick(row: dict[str, Any], name: str) -> Any:
    for key in FIELDS[name]:
        if row.get(key) is not None:
            return row[key]
    return None


def _at(value: Any) -> datetime:
    if isinstance(value, bool) or value is None:
        raise ValueError("no time")
    if isinstance(value, int | float):  # epoch seconds, or milliseconds
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _verdict(value: Any) -> str:
    word = str(value or "").strip().lower()
    return "ALLOW" if word in ALLOW else "BLOCK" if word in BLOCK else "UNKNOWN"


def _event(
    vm_id: str,
    at: datetime,
    host: Any,
    port: Any,
    verdict: str,
    source: str,
    reason: Any,
) -> dict[str, Any]:
    if not host:
        raise ValueError("no destination")
    return {
        "vm_id": vm_id,
        "at": at.isoformat().replace("+00:00", "Z"),
        "dst_host": str(host)[:253],
        "dst_port": int(port or 0),
        "verdict": verdict,
        "source": source,
        "reason": str(reason)[:100] if reason else None,
    }


def load_vms(raw: dict[str, Any]) -> tuple[dict[str, str], set[str], set[str]]:
    """(ip -> vm_id, the ips two VMs claim, the vm_ids that must never certify)."""
    owners: dict[str, list[str]] = {}
    non_cert: set[str] = set()
    for vm_id, entry in raw.items():
        if isinstance(entry, str):
            ip, mode = entry, CERTIFYING_MODE
        else:
            ip, mode = entry["ip"], entry.get("mode", CERTIFYING_MODE)
        owners.setdefault(str(ip), []).append(vm_id)
        if mode != CERTIFYING_MODE:
            non_cert.add(vm_id)
    return (
        {ip: ids[0] for ip, ids in owners.items() if len(ids) == 1},
        {ip for ip, ids in owners.items() if len(ids) > 1},
        non_cert,
    )


def collect(
    access: Iterable[str], vms: dict[str, Any], tap: Iterable[str] = ()
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """The events, oldest first, and the counters: lines, unknown_ip, ambiguous_ip, non_certifying, bad."""
    by_ip, ambiguous, non_cert = load_vms(vms)
    out: list[dict[str, Any]] = []
    n: Counter[str] = Counter()
    for source, lines in (("L7_PROXY", access), ("HOST_TAP", tap)):
        for line in lines:
            if not line.strip():
                continue
            n["lines"] += 1
            try:
                row = json.loads(line)
                if source == "L7_PROXY":
                    ip = str(_pick(row, "ip"))
                    if ip in ambiguous:
                        n["ambiguous_ip"] += 1
                        continue
                    vm_id = by_ip.get(ip)
                    if vm_id is None:
                        n["unknown_ip"] += 1
                        continue
                else:
                    vm_id = str(row["vm_id"])
                if vm_id in non_cert:
                    n["non_certifying"] += 1
                    continue
                out.append(
                    _event(
                        vm_id,
                        _at(_pick(row, "at")),
                        _pick(row, "host"),
                        _pick(row, "port"),
                        _verdict(_pick(row, "verdict")),
                        source,
                        _pick(row, "reason"),
                    )
                )
            except (ValueError, KeyError, TypeError, AttributeError):
                n["bad"] += 1
    out.sort(key=lambda e: e["at"])
    return out, n


def write_atomic(path: Path, events: list[dict[str, Any]]) -> None:
    """Replace the file in one step: the reader never sees half of it."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(e, separators=(",", ":")) + "\n" for e in events)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Write one EgressEvent line per sandbox egress attempt."
    )
    p.add_argument("--access", type=Path, required=True, help="CubeEgress access.jsonl")
    p.add_argument("--vms", type=Path, required=True, help="VM address map (JSON)")
    p.add_argument("--tap", type=Path, help="tap capture list (JSONL), optional")
    p.add_argument(
        "--out", type=Path, default=os.environ.get("SANDBOX_EGRESS_LOG_PATH")
    )
    a = p.parse_args(argv)
    if a.out is None:
        print(
            "egress collector: no --out and no SANDBOX_EGRESS_LOG_PATH", file=sys.stderr
        )
        return 2
    try:
        vms = json.loads(a.vms.read_text(encoding="utf-8"))
        access = a.access.read_text(encoding="utf-8", errors="replace").splitlines()
        tap = (
            a.tap.read_text(encoding="utf-8", errors="replace").splitlines()
            if a.tap
            else []
        )
        events, n = collect(access, vms, tap)
        write_atomic(Path(a.out), events)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:  # an input we cannot read: no output
        print(f"egress collector: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"egress collector: wrote {len(events)} events; {dict(n)}", file=sys.stderr)
    return (
        2 if n["bad"] else 0
    )  # unreadable lines are a failure, never "nothing attempted"


if __name__ == "__main__":
    sys.exit(main())
