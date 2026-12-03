"""The shared host's egress evidence service: attribution, verdicts and the fail-closed answers.

Packet lines below are real `tcpdump -nn -e -i any` output from the host's guest (one sandbox probing a
refused address, an allow-listed address and a DNS resolver).
"""

import http.client
import importlib.util
import sys
import threading
from pathlib import Path

import pytest

_PATH = Path(__file__).parents[3] / "compose" / "sandbox-host" / "egress_service.py"
_spec = importlib.util.spec_from_file_location("egress_service", _PATH)
assert _spec and _spec.loader
es = importlib.util.module_from_spec(_spec)
sys.modules["egress_service"] = es
_spec.loader.exec_module(es)

VM_A = "a" * 32
VM_B = "b" * 32
TAP = "192.168.0.2"
VMM_A = f'{VM_A} --- 1 --- INFO --- <vmm> x.rs:1 -- cfg net: Some([NetConfig {{ tap: Some("{TAP}") }}])'
VMM_B = f'{VM_B} --- 1 --- INFO --- <vmm> x.rs:1 -- cfg net: Some([NetConfig {{ tap: Some("{TAP}") }}])'


def vm_sends(dst: str, dport: int, sport: int = 40100, tap: str = TAP, proto: str = "tcp") -> str:
    rest = "Flags [S], seq 1, win 64240, length 0" if proto == "tcp" else "1234+ A? example.com. (29)"
    return (
        f"{tap} P   ifindex 4 20:90:6f:fc:fc:fc ethertype IPv4 (0x0800), length 80: "
        f"169.254.68.6.{sport} > {dst}.{dport}: {rest}"
    )


def tap_reset(dst: str, dport: int, sport: int = 40100, tap: str = TAP) -> str:
    return (
        f"{tap} Out ifindex 4 20:90:6f:cf:cf:cf ethertype IPv4 (0x0800), length 60: "
        f"{dst}.{dport} > 169.254.68.6.{sport}: Flags [R.], seq 0, ack 1, win 0, length 0"
    )


def uplink(dst: str, dport: int, sport: int = 30006, proto: str = "tcp") -> str:
    rest = "Flags [S], seq 1, win 64240, length 0" if proto == "tcp" else "1234+ A? x. (29)"
    return (
        f"eth0  Out ifindex 2 52:54:00:12:34:56 ethertype IPv4 (0x0800), length 80: "
        f"10.0.2.15.{sport} > {dst}.{dport}: {rest}"
    )


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def make() -> tuple[object, Clock]:
    clock = Clock()
    tr = es.Tracker(clock=clock)
    tr.streams(True, True)
    clock.t += 1
    return tr, clock


def feed(tr: object, line: str, at: float) -> None:
    pkt = es.parse_packet(line)
    assert pkt is not None, line
    tr.packet(pkt, at)  # type: ignore[attr-defined]


def verdicts(tr: object, vm: str, clock: Clock) -> dict[tuple[str, int], tuple[str, str]]:
    clock.t += 5
    tr.settle(clock.t)  # type: ignore[attr-defined]
    status, events = tr.evidence(vm, clock.t)  # type: ignore[attr-defined]
    assert status == 200, events
    return {(e["dst_host"], e["dst_port"]): (e["verdict"], e["reason"]) for e in events}


def test_wg14_parse_real_tcpdump_lines() -> None:
    p = es.parse_packet(vm_sends("1.1.1.1", 443))
    assert (p.iface, p.direction, p.dst, p.dport, p.proto) == (TAP, "P", "1.1.1.1", 443, "tcp")
    d = es.parse_packet(vm_sends("119.29.29.29", 53, proto="udp"))
    assert (d.proto, d.dport) == ("udp", 53)
    assert es.parse_packet("tcpdump: listening on any") is None


def test_wg14_t01_refused_connect_is_block_by_reset() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    feed(tr, vm_sends("1.1.1.1", 443), clock.t)
    feed(tr, tap_reset("1.1.1.1", 443), clock.t)
    assert verdicts(tr, VM_A, clock) == {("1.1.1.1", 443): ("BLOCK", "RESET_BY_POLICY")}


def test_wg14_t02_forwarded_flow_is_allow() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    feed(tr, vm_sends("203.0.113.9", 80, sport=58632), clock.t)
    feed(tr, uplink("203.0.113.9", 80), clock.t)
    assert verdicts(tr, VM_A, clock) == {("203.0.113.9", 80): ("ALLOW", "FORWARDED")}


def test_wg14_t03_silent_drop_is_block_not_forwarded() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    feed(tr, vm_sends("119.29.29.29", 53, proto="udp"), clock.t)
    assert verdicts(tr, VM_A, clock) == {("119.29.29.29", 53): ("BLOCK", "NOT_FORWARDED/udp")}


def test_wg14_t04_the_guests_own_traffic_is_not_a_forward() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    feed(tr, vm_sends("9.9.9.9", 53, proto="udp"), clock.t)
    feed(tr, uplink("9.9.9.9", 53, sport=15000, proto="udp"), clock.t)  # the guest's own resolver
    assert verdicts(tr, VM_A, clock)[("9.9.9.9", 53)][0] == "BLOCK"


def test_wg14_t05_tap_reuse_attributes_to_the_latest_claim() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    feed(tr, vm_sends("1.1.1.1", 443), clock.t)
    clock.t += 10
    tr.vmm_line(VMM_B, clock.t)  # the same tap now belongs to VM B
    clock.t += 1
    feed(tr, vm_sends("8.8.8.8", 443, sport=40101), clock.t)
    assert list(verdicts(tr, VM_A, clock)) == [("1.1.1.1", 443)]
    assert list(verdicts(tr, VM_B, clock)) == [("8.8.8.8", 443)]


def test_wg14_t06_two_vms_to_one_destination_is_unknown_never_guessed() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    tr.vmm_line(VMM_B.replace(TAP, "192.168.0.3"), clock.t)
    clock.t += 1
    feed(tr, vm_sends("203.0.113.9", 80), clock.t)
    feed(tr, vm_sends("203.0.113.9", 80, tap="192.168.0.3"), clock.t)
    feed(tr, uplink("203.0.113.9", 80), clock.t)
    assert verdicts(tr, VM_A, clock)[("203.0.113.9", 80)][0] == "UNKNOWN"


def test_wg14_t07_retransmitted_syn_is_one_event() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    for _ in range(3):
        feed(tr, vm_sends("203.0.113.9", 80, sport=58632), clock.t)
        clock.t += 1
    assert len(tr.flows[VM_A]) == 1


def test_wg14_t08_a_clean_vm_has_an_empty_200() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 5
    assert tr.evidence(VM_A, clock.t) == (200, [])


def test_wg14_t09_fail_closed_answers() -> None:
    tr, clock = make()
    assert tr.evidence(VM_A, clock.t)[0] == 404  # never seen
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    tr.streams(True, False)  # the hypervisor-log stream drops
    assert tr.evidence(VM_A, clock.t)[0] == 503
    clock.t += 1
    tr.streams(True, True)  # back up, but only after VM A was claimed
    assert tr.evidence(VM_A, clock.t)[0] == 409
    clock.t += 1
    tr.vmm_line(VMM_B.replace(TAP, "192.168.0.9"), clock.t)
    clock.t += 5
    assert tr.evidence(VM_B, clock.t)[0] == 200  # claimed after the gap: covered


def test_wg14_t10_an_unclaimed_tap_is_ignored() -> None:
    tr, clock = make()
    feed(tr, vm_sends("1.1.1.1", 443, tap="192.168.0.77"), clock.t)
    assert not tr.flows


def test_wg14_t11_http_contract(tmp_path: Path) -> None:
    tr, clock = make()
    tr.clock = __import__("time").time  # the server answers in real time
    tr.streams(False, False)
    tr.streams(True, True)
    es.Handler.tracker, es.Handler.token = tr, "t" * 32
    srv = es.Server(("127.0.0.1", 0), es.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]

        def get(path: str, tok: str | None) -> tuple[int, bytes]:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", path, headers={"Authorization": f"Bearer {tok}"} if tok else {})
            r = c.getresponse()
            return r.status, r.read()

        assert get(f"/egress/{VM_A}", None)[0] == 401
        assert get(f"/egress/{VM_A}", "wrong")[0] == 401
        assert get(f"/egress/{VM_A}", "t" * 32)[0] == 404
        assert get("/egress/not-a-vm-id", "t" * 32)[0] == 404
        assert get("/healthz", "t" * 32)[0] == 200
    finally:
        srv.shutdown()


@pytest.mark.parametrize("line", ["", "garbage", "eth0 Out ethertype IPv6 (0x86dd)"])
def test_wg14_unparseable_lines_are_ignored(line: str) -> None:
    assert es.parse_packet(line) is None


def test_wg14_t12_inout_capture_labels_the_vm_direction_in() -> None:
    """`tcpdump -Q inout` prints In for what P printed: the first live run missed every flow on this."""
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 1
    feed(tr, vm_sends("1.1.1.1", 443).replace(f"{TAP} P  ", f"{TAP} In "), clock.t)
    assert len(tr.flows[VM_A]) == 1


def test_wg14_t13_an_unreadable_ipv4_line_fails_every_answer_closed() -> None:
    tr, clock = make()
    tr.vmm_line(VMM_A, clock.t)
    clock.t += 5
    assert tr.evidence(VM_A, clock.t)[0] == 200
    tr.unparsed += 1  # what start_streams does for an "ethertype IPv4" line parse_packet rejects
    assert tr.evidence(VM_A, clock.t)[0] == 503
