#!/usr/bin/env python3
"""Per-run egress evidence for the shared CubeSandbox host (WG-14, ADR 0023 decision 8, ADR 0052).

Serves `GET /egress/<vm_id>` (bearer token) exactly as `HttpEgressReader` expects: a JSONL body of
`EgressEvent` lines, 200 only when the capture was continuous for the whole life of that VM. Anything
else is an answer the worker turns into EGRESS_LOG_UNAVAILABLE: never an empty 200 that means "nothing
was attempted" unless that is what was observed.

Where the evidence comes from (all inside the QEMU guest, over one ssh connection each):
  * `tcpdump` on every sandbox tap. CubeSandbox names a tap after the VM's address (e.g. `192.168.0.2`)
    and its eBPF policy runs *after* the capture hook, so a packet that the policy then drops is still
    seen. The first packet of every flow the VM starts is one event (source HOST_TAP);
  * the same capture on `eth0` (the guest's uplink): a flow that leaves there was forwarded (ALLOW);
    a TCP reset from the tap, or no forwarding within the settle window, is BLOCK;
  * the hypervisor log: `<sandbox id> ... tap: Some("<address>")` says which VM owns which tap, from the
    moment the VM is restored. A tap is reused, so a flow belongs to the latest claim at or before it.

Honesty rules: both streams must have been up, uninterrupted, since before the VM was claimed (else 409);
while either is down every answer is 503; a flow whose forwarding cannot be told apart from another VM's
flow to the same destination is UNKNOWN, never guessed. Stdlib only; secrets are never logged.

Environment: CUBE_EGRESS_LISTEN (host:port, default 127.0.0.1:23090), CUBE_EGRESS_TOKEN_FILE,
CUBE_EGRESS_EVENTS (audit JSONL, optional), CUBE_EGRESS_SSH (the ssh command prefix to the guest).
"""

from __future__ import annotations

import argparse
import hmac
import http.server
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

SETTLE_S = 3.0  # a flow with no forwarding after this long was not forwarded
RETAIN_S = 24 * 3600
MAX_EVENTS_PER_VM = 1000
UPLINK = "eth0"
# The guest's own sockets use 10000-19999 (net.ipv4.ip_local_port_range here); cubevs SNATs a sandbox flow to
# a source port from MAX_PORT_START = 30000 up (CubeNet/src/cubevs.h). So an uplink packet above that line
# is a forwarded sandbox flow, and the guest's own traffic to the same destination cannot be mistaken for it.
SNAT_PORT_MIN = 30000
TAP_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
VM_ID_RE = re.compile(r"^[0-9a-f]{32}$")
VMM_RE = re.compile(r'^([0-9a-f]{32}) --- .*\btap: Some\("(\d{1,3}(?:\.\d{1,3}){3})"\)')
# `tcpdump -nn -t -e -l` (no timestamp: the service stamps arrival itself): "<iface> <P|Out|In> ... ethertype IPv4 ...: a.b.c.d[.port] > e.f.g.h[.port]: <rest>"
PKT_RE = re.compile(
    r"^(?P<iface>\S+)\s+(?P<dir>P|Out|In|B|M)\s.*?ethertype IPv4 \(0x0800\), length \d+: "
    r"(?P<src>\d+\.\d+\.\d+\.\d+)(?:\.(?P<sport>\d+))? > "
    r"(?P<dst>\d+\.\d+\.\d+\.\d+)(?:\.(?P<dport>\d+))?: (?P<rest>.*)$"
)
# SYN (not SYN-ACK), any UDP, any ICMP echo: the first packet of something the VM started.
CAPTURE_FILTER = (
    "ip and ((tcp and tcp[tcpflags] & (tcp-syn|tcp-ack) = tcp-syn) or "
    "tcp[tcpflags] & tcp-rst != 0 or udp or icmp)"
)


@dataclass
class Packet:
    iface: str
    direction: str
    src: str
    sport: int
    dst: str
    dport: int
    proto: str
    rest: str


def parse_packet(line: str) -> Packet | None:
    m = PKT_RE.match(line.strip())
    if not m:
        return None
    rest = m.group("rest")
    proto = (
        "tcp"
        if rest.startswith("Flags [")
        else "icmp"
        if rest.startswith("ICMP")
        else "udp"
    )
    return Packet(
        m.group("iface"),
        m.group("dir"),
        m.group("src"),
        int(m.group("sport") or 0),
        m.group("dst"),
        int(m.group("dport") or 0),
        proto,
        rest,
    )


@dataclass
class Flow:
    vm_id: str
    at: float
    dst: str
    dport: int
    proto: str
    verdict: str | None = None
    reason: str | None = None


@dataclass
class Claim:
    vm_id: str
    tap: str
    at: float


@dataclass
class Tracker:
    """Pure state: feed it parsed lines with the time they arrived; ask it for a VM's evidence."""

    clock: Callable[[], float] = time.time
    claims: dict[str, list[Claim]] = field(default_factory=lambda: defaultdict(list))
    vms: dict[str, Claim] = field(default_factory=dict)
    flows: dict[str, list[Flow]] = field(default_factory=lambda: defaultdict(list))
    seen: dict[tuple[str, str, int, int], Flow] = field(default_factory=dict)
    forwarded: list[tuple[float, str, int, str]] = field(default_factory=list)
    up_since: float | None = None  # both streams continuously up since
    unparsed: int = 0  # IPv4 capture lines this parser could not read: any makes every answer 503
    taps_seen: int = 0  # packets read from sandbox taps (the health endpoint reports it)
    lock: threading.Lock = field(default_factory=threading.Lock)

    # ---- stream health -------------------------------------------------------------------------
    def streams(self, tap_up: bool, vmm_up: bool) -> None:
        with self.lock:
            if tap_up and vmm_up:
                if self.up_since is None:
                    self.up_since = self.clock()
            else:
                self.up_since = None

    # ---- inputs ----------------------------------------------------------------------------------
    def vmm_line(self, line: str, now: float) -> None:
        m = VMM_RE.match(line)
        if not m:
            return
        vm_id, tap = m.group(1), m.group(2)
        with self.lock:
            if vm_id in self.vms:
                return
            claim = Claim(vm_id, tap, now)
            self.vms[vm_id] = claim
            self.claims[tap].append(claim)

    def packet(self, pkt: Packet, now: float) -> None:
        with self.lock:
            if TAP_RE.match(pkt.iface):
                self.taps_seen += 1
            if TAP_RE.match(pkt.iface) and pkt.direction in ("P", "In"):  # the VM sent it (`-Q inout` says In)
                self._vm_sent(pkt, now)
            elif TAP_RE.match(pkt.iface) and pkt.direction == "Out" and "R" in pkt.rest[:12]:
                self._reset(pkt)
            elif (
                pkt.iface == UPLINK
                and pkt.direction == "Out"
                and (pkt.proto == "icmp" or pkt.sport >= SNAT_PORT_MIN)
            ):
                self.forwarded.append((now, pkt.dst, pkt.dport, pkt.proto))

    def _owner(self, tap: str, now: float) -> Claim | None:
        owner = None
        for c in self.claims.get(tap, ()):
            if c.at <= now + 0.5:
                owner = c
        return owner

    def _vm_sent(self, pkt: Packet, now: float) -> None:
        owner = self._owner(pkt.iface, now)
        if owner is None:
            return  # a tap nobody claimed since we started: no VM to blame, and nothing to attribute
        key = (pkt.iface, pkt.proto, pkt.dst + ":" + str(pkt.dport), pkt.sport)
        if key in self.seen and self.seen[key].vm_id == owner.vm_id and now - self.seen[key].at < 120:
            return  # a retransmission of a flow we already have
        flow = Flow(owner.vm_id, now, pkt.dst, pkt.dport, pkt.proto)
        self.seen[key] = flow
        self.flows[owner.vm_id].append(flow)

    def _reset(self, pkt: Packet) -> None:
        # The policy answers a refused TCP connect with a reset from the destination's address.
        for f in reversed(self.flows_on_tap(pkt.iface)):
            if f.proto == "tcp" and f.dst == pkt.src and f.dport == pkt.sport and f.verdict is None:
                f.verdict, f.reason = "BLOCK", "RESET_BY_POLICY"
                return

    def flows_on_tap(self, tap: str) -> list[Flow]:
        ids = {c.vm_id for c in self.claims.get(tap, ())}
        return [f for v in ids for f in self.flows.get(v, ())]

    # ---- verdicts ------------------------------------------------------------------------------
    def settle(self, now: float) -> int:
        """Decide every undecided flow older than the settle window; returns how many are still open."""
        with self.lock:
            open_flows = 0
            pending = [f for fl in self.flows.values() for f in fl if f.verdict is None]
            groups: dict[tuple[str, int, str], list[Flow]] = defaultdict(list)
            for f in pending:
                groups[(f.dst, f.dport, f.proto)].append(f)
            for (dst, dport, proto), fl in groups.items():
                fl.sort(key=lambda f: f.at)
                out = [t for t, d, p, pr in self.forwarded if d == dst and p == dport and pr == proto]
                for f in fl:
                    if now - f.at < SETTLE_S:
                        open_flows += 1
                        continue
                    near = [t for t in out if f.at - 0.2 <= t <= f.at + SETTLE_S]
                    rivals = [
                        g
                        for g in self.flows_all()
                        if (g.dst, g.dport, g.proto) == (dst, dport, proto)
                        and g is not f
                        and g.vm_id != f.vm_id
                        and abs(g.at - f.at) <= SETTLE_S
                    ]
                    if near and rivals:
                        f.verdict, f.reason = "UNKNOWN", "AMBIGUOUS_FORWARD"
                    elif near:
                        f.verdict, f.reason = "ALLOW", "FORWARDED"
                    else:
                        f.verdict, f.reason = "BLOCK", "NOT_FORWARDED"
            cutoff = now - 60
            self.forwarded = [x for x in self.forwarded if x[0] >= cutoff]
            for vm in [v for v, c in self.vms.items() if now - c.at > RETAIN_S]:
                self.flows.pop(vm, None)
                del self.vms[vm]
            return open_flows

    def flows_all(self) -> list[Flow]:
        return [f for fl in self.flows.values() for f in fl]

    # ---- the answer ------------------------------------------------------------------------------
    def evidence(self, vm_id: str, now: float) -> tuple[int, list[dict[str, Any]] | str]:
        with self.lock:
            up_since = self.up_since
            claim = self.vms.get(vm_id)
        if up_since is None:
            return 503, "capture is down"
        if self.unparsed:
            return 503, "capture output is not understood"
        if claim is None:
            return 404, "no such sandbox seen since capture started"
        if claim.at < up_since:
            return 409, "capture was interrupted after this sandbox started"
        deadline = now + SETTLE_S + 1.5
        while self.settle(self.clock()) and self.clock() < deadline:
            time.sleep(0.2)
        self.settle(self.clock())
        with self.lock:
            out = []
            for f in self.flows.get(vm_id, [])[:MAX_EVENTS_PER_VM]:
                out.append(
                    {
                        "vm_id": vm_id,
                        "at": datetime.fromtimestamp(f.at, UTC).isoformat(),
                        "dst_host": f.dst,
                        "dst_port": f.dport,
                        "verdict": f.verdict or "UNKNOWN",
                        "source": "HOST_TAP",
                        "reason": (f.reason or "UNSETTLED") + ("" if f.proto == "tcp" else f"/{f.proto}"),
                    }
                )
            return 200, out


# ---- guest streams -------------------------------------------------------------------------------
class Stream(threading.Thread):
    """One long-lived `ssh guest <command>`; reconnects with backoff, reports up/down, feeds lines."""

    def __init__(
        self,
        name: str,
        argv: list[str],
        ready: str,
        on_line: Callable[[str, float], None],
        on_state: Callable[[bool], None],
    ) -> None:
        super().__init__(daemon=True, name=name)
        self.argv, self.ready, self.on_line, self.on_state = argv, ready, on_line, on_state

    def run(self) -> None:
        delay = 1.0
        while True:
            self.on_state(False)
            try:
                proc = subprocess.Popen(
                    self.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
                )
            except OSError:
                time.sleep(delay)
                continue
            up = False
            assert proc.stdout is not None
            for line in proc.stdout:
                if not up and self.ready in line:
                    up = True
                    delay = 1.0
                    self.on_state(True)
                    continue
                if up:
                    self.on_line(line.rstrip("\n"), time.time())
            proc.wait()
            self.on_state(False)
            print(f"stream {self.name} ended (exit {proc.returncode}); reconnecting", file=sys.stderr, flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 15.0)


def start_streams(tracker: Tracker, ssh: list[str], events_path: str | None) -> None:
    state = {"tap": False, "vmm": False}

    def set_state(which: str) -> Callable[[bool], None]:
        def fn(up: bool) -> None:
            state[which] = up
            tracker.streams(state["tap"], state["vmm"])

        return fn

    def tap_line(line: str, now: float) -> None:
        pkt = parse_packet(line)
        if pkt:
            tracker.packet(pkt, now)
        elif "ethertype IPv4" in line:
            tracker.unparsed += 1  # a packet line we cannot read must never become "nothing happened"

    path = "/usr/sbin:/usr/bin:/bin"
    tcpdump = (
        f"sudo env PATH={path} sh -c 'echo READY; exec tcpdump -nn -l -t -e -i any -Q inout \"{CAPTURE_FILTER}\" 2>&1'"
    )
    tail = f"sudo env PATH={path} sh -c 'echo READY; exec tail -n0 -F /data/log/CubeVmm/vmm.log'"
    Stream("tap", [*ssh, tcpdump], "READY", tap_line, set_state("tap")).start()
    Stream("vmm", [*ssh, tail], "READY", tracker.vmm_line, set_state("vmm")).start()
    if events_path:
        threading.Thread(target=_audit_loop, args=(tracker, events_path), daemon=True).start()


def _audit_loop(tracker: Tracker, path: str) -> None:
    """Append each settled flow once to the audit file (the durable copy of what the service served)."""
    written: set[int] = set()
    while True:
        time.sleep(2)
        tracker.settle(tracker.clock())
        with tracker.lock:
            fresh = [f for f in tracker.flows_all() if f.verdict and id(f) not in written]
        if fresh:
            with open(path, "a", encoding="utf-8") as fh:
                for f in fresh:
                    written.add(id(f))
                    fh.write(
                        json.dumps(
                            {
                                "vm_id": f.vm_id,
                                "at": datetime.fromtimestamp(f.at, UTC).isoformat(),
                                "dst_host": f.dst,
                                "dst_port": f.dport,
                                "verdict": f.verdict,
                                "source": "HOST_TAP",
                                "reason": f.reason,
                            }
                        )
                        + "\n"
                    )
        if len(written) > 100000:
            written.clear()


# ---- HTTP ------------------------------------------------------------------------------------------
class Handler(http.server.BaseHTTPRequestHandler):
    tracker: Tracker
    token: str
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send(self, status: int, body: bytes, ctype: str = "text/plain") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        got = self.headers.get("Authorization", "")
        if not got.startswith("Bearer ") or not hmac.compare_digest(got[7:], self.token):
            return self._send(401, b"unauthorized")
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            t = self.tracker
            up = t.up_since is not None and not t.unparsed
            return self._send(200 if up else 503, f"{'up' if up else 'capture down'} taps_seen={t.taps_seen}".encode())
        m = re.fullmatch(r"/egress/([0-9a-zA-Z]{1,64})", path)
        if not m or not VM_ID_RE.match(m.group(1)):
            return self._send(404, b"not found")
        status, data = self.tracker.evidence(m.group(1), time.time())
        if status != 200:
            return self._send(status, str(data).encode())
        assert isinstance(data, list)
        body = "".join(json.dumps(e) + "\n" for e in data).encode()
        self._send(200, body, "application/x-ndjson")


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = True

    def server_bind(self) -> None:
        import socket

        # Linux IP_FREEBIND: bind the bridge address before Docker has created the bridge at boot.
        self.socket.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_FREEBIND", 15), 1)
        super().server_bind()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.parse_args(argv[1:])
    token = open(os.environ["CUBE_EGRESS_TOKEN_FILE"], encoding="utf-8").read().strip()
    if len(token) < 24:
        raise SystemExit("the egress token is too short")
    host, _, port = os.environ.get("CUBE_EGRESS_LISTEN", "127.0.0.1:23090").rpartition(":")
    ssh = shlex.split(
        os.environ.get(
            "CUBE_EGRESS_SSH",
            "ssh -p 10022 -i %s -o BatchMode=yes -o StrictHostKeyChecking=accept-new "
            "-o ServerAliveInterval=5 -o ServerAliveCountMax=2 opencloudos@127.0.0.1"
            % os.path.expanduser("~/.ssh/cubesandbox_guest_ed25519"),
        )
    )
    tracker = Tracker()
    start_streams(tracker, ssh, os.environ.get("CUBE_EGRESS_EVENTS"))
    Handler.tracker, Handler.token = tracker, token
    server = Server((host, int(port)), Handler)
    print(f"egress evidence on {host}:{port}", file=sys.stderr, flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
