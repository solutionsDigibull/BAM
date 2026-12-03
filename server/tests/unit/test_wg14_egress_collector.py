"""WG14-T04: the host collector's lines carry the source and a verdict (no host needed)."""

import importlib.util
import json
from pathlib import Path

from sbam_contracts.sandbox import EgressEvent, EgressSource, EgressVerdict
from sbam_workers.sandbox.egress import read_events

_PATH = Path(__file__).parents[3] / "compose" / "sandbox-host" / "egress_collector.py"
_spec = importlib.util.spec_from_file_location("egress_collector", _PATH)
assert _spec and _spec.loader
ec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ec)

VMS = {"vmaaa": "10.0.0.5", "vmbbb": "10.0.0.6"}


def _access(ip: str, host: str, action: str, t: str = "2026-12-01T10:00:00Z") -> str:
    return json.dumps({"time": t, "src_ip": ip, "host": host, "port": 443, "action": action})


def test_wg14_t04_collector_line_carries_source_and_verdict() -> None:
    tap = json.dumps(
        {
            "vm_id": "vmaaa",
            "at": "2026-12-01T10:00:02Z",
            "dst_host": "1.1.1.1",
            "dst_port": 8443,
            "verdict": "BLOCK",
            "reason": "RST_AT_GATEWAY",
        }
    )
    events, n = ec.collect(
        [
            _access("10.0.0.5", "api.example.org", "allow"),
            _access("10.0.0.5", "x.org", "deny", "2026-12-01T10:00:01Z"),
        ],
        VMS,
        [tap],
    )
    parsed = [EgressEvent.model_validate(e) for e in events]  # the reader's own contract
    assert [(e.source, e.verdict) for e in parsed] == [
        (EgressSource.L7_PROXY, EgressVerdict.ALLOW),
        (EgressSource.L7_PROXY, EgressVerdict.BLOCK),
        (EgressSource.HOST_TAP, EgressVerdict.BLOCK),
    ]
    assert parsed[2].reason == "RST_AT_GATEWAY" and not n["bad"]


def test_wg14_t04_an_unreadable_verdict_is_unknown_not_allow() -> None:
    events, _ = ec.collect([_access("10.0.0.5", "a.org", "???")], VMS)
    assert events[0]["verdict"] == "UNKNOWN"


def test_wg14_t04_unknown_and_shared_ips_are_skipped_and_counted() -> None:
    shared = {"vmaaa": "10.0.0.5", "vmbbb": "10.0.0.5"}
    events, n = ec.collect([_access("9.9.9.9", "a.org", "allow")], VMS)
    assert events == [] and n["unknown_ip"] == 1
    events, n = ec.collect([_access("10.0.0.5", "a.org", "allow")], shared)
    assert events == [] and n["ambiguous_ip"] == 1


def test_wg14_t04_local_docker_vms_get_no_evidence() -> None:
    vms = {"vmaaa": {"ip": "10.0.0.5", "mode": "LOCAL_DOCKER_NONCERT"}}
    events, n = ec.collect([_access("10.0.0.5", "a.org", "allow")], vms)
    assert events == [] and n["non_certifying"] == 1


def test_wg14_t04_a_bad_line_is_counted_and_fails_the_run(tmp_path: Path) -> None:
    access, vms, out = tmp_path / "a.jsonl", tmp_path / "v.json", tmp_path / "out.jsonl"
    access.write_text(_access("10.0.0.5", "a.org", "allow") + "\nnot json\n")
    vms.write_text(json.dumps(VMS))
    code = ec.main(["--access", str(access), "--vms", str(vms), "--out", str(out)])
    assert code == 2  # never "nothing attempted"
    assert len(read_events(out, "vmaaa")) == 1  # and the good line is still evidence


def test_wg14_t04_a_missing_input_leaves_the_old_output(tmp_path: Path) -> None:
    out, vms = tmp_path / "out.jsonl", tmp_path / "v.json"
    out.write_text("keep\n")
    vms.write_text(json.dumps(VMS))
    code = ec.main(["--access", str(tmp_path / "none"), "--vms", str(vms), "--out", str(out)])
    assert code == 2 and out.read_text() == "keep\n"


def test_wg14_t04_epoch_and_iso_times_are_read() -> None:
    assert ec._at(1764583200) == ec._at(1764583200000) == ec._at("2025-12-01T10:00:00Z")
