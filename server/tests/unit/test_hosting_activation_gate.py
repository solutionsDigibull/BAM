"""Real local FIFO/shell protocol; no Docker, secret files or host settings."""

import importlib
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
gates_module = importlib.import_module("activation_gate")
SCRIPT = Path(__file__).resolve().parents[3] / "scripts/hosting/activation-gate.sh"
ACT = "f" * 32


def setup_gate(tmp_path: Path) -> Any:
    root = tmp_path / "gates"
    root.mkdir(mode=0o700)
    gates = gates_module.ActivationGates(root, ACT)
    gate = gates.prepare("job", os.geteuid(), os.getegid())
    return gates, gate


def child(gate: Any, marker: Path, activation: str = ACT) -> subprocess.Popen[bytes]:
    return (
        subprocess.Popen(  # noqa: S603 - fixed shell/script; fixture paths are positional arguments
            (
                "/bin/sh",
                str(SCRIPT),
                str(gate.path),
                activation,
                "/bin/sh",
                "-c",
                'printf job-ran > "$1"',
                "job",
                str(marker),
            ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env={"PATH": "/usr/bin:/bin"},
        )
    )


def entered(gates: Any) -> None:
    deadline = time.monotonic() + 3
    while not gates.entered("job"):
        assert time.monotonic() < deadline
        time.sleep(0.01)


def finish(process: subprocess.Popen[bytes], gates: Any) -> None:
    try:
        gates.close_all()
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=2)


def test_gate_command_blocked_until_verified_one_use_release(tmp_path: Path) -> None:
    gates, gate = setup_gate(tmp_path)
    marker = tmp_path / "ran"
    process = child(gate, marker)
    try:
        entered(gates)
        assert not marker.exists()
        checked = []
        gates.release("job", lambda: checked.append("verified"), time.monotonic() + 3)
        stdout, stderr = process.communicate(timeout=3)
        assert process.returncode == 0
        assert stdout == stderr == b""
        assert marker.read_text() == "job-ran"
        assert checked == ["verified"]
        with pytest.raises(gates_module.ActivationError):
            gates.release("job", lambda: None, time.monotonic() + 3)
    finally:
        finish(process, gates)


def test_gate_verifier_failure_never_executes_job(tmp_path: Path) -> None:
    gates, gate = setup_gate(tmp_path)
    marker = tmp_path / "ran"
    process = child(gate, marker)

    def reject() -> None:
        raise gates_module.ActivationError("kernel_proof_missing")

    try:
        entered(gates)
        with pytest.raises(gates_module.ActivationError, match=r"^kernel_proof_missing$"):
            gates.release("job", reject, time.monotonic() + 3)
        assert not marker.exists()
        assert "job" not in gates.released
    finally:
        finish(process, gates)


def test_gate_child_has_no_permission_to_write_release(tmp_path: Path) -> None:
    gates, gate = setup_gate(tmp_path)
    try:
        if os.geteuid() != 0:
            with pytest.raises(PermissionError):
                os.open(gate.path / "release", os.O_WRONLY | os.O_NONBLOCK)
        assert (gate.path / "release").stat().st_mode & 0o777 == 0o440
        assert gate.write_fd not in (0, 1, 2)
        assert not os.get_inheritable(gate.write_fd)
    finally:
        gates.close_all()


def test_gate_release_before_entry_refused(tmp_path: Path) -> None:
    gates, _ = setup_gate(tmp_path)
    try:
        with pytest.raises(gates_module.ActivationError, match=r"^activation_gate_not_entered$"):
            gates.release("job", lambda: None, time.monotonic() + 1)
    finally:
        gates.close_all()


def test_gate_release_path_substitution_refused(tmp_path: Path) -> None:
    gates, gate = setup_gate(tmp_path)
    marker = tmp_path / "ran"
    process = child(gate, marker)
    try:
        entered(gates)
        (gate.path / "release").unlink()
        os.mkfifo(gate.path / "release", 0o440)
        with pytest.raises(gates_module.ActivationError, match=r"^activation_gate_changed$"):
            gates.release("job", lambda: None, time.monotonic() + 1)
        assert not marker.exists()
    finally:
        finish(process, gates)


def test_gate_wrong_activation_never_executes(tmp_path: Path) -> None:
    gates, gate = setup_gate(tmp_path)
    marker = tmp_path / "ran"
    process = child(gate, marker, "e" * 32)
    try:
        deadline = time.monotonic() + 3
        while (gate.path / "entered").stat().st_size == 0:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        with pytest.raises(gates_module.ActivationError, match=r"^activation_gate_changed$"):
            gates.entered("job")
        assert not marker.exists()
    finally:
        finish(process, gates)
