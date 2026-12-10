"""Synthetic Docker transport/ownership integration; never starts a container."""

import importlib
import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
runtime = importlib.import_module("docker_activation")
command = importlib.import_module("owned_command")
GEN = Path("/run/sbam/v2-" + "a" * 32)
ACT = "f" * 32
IMAGE = "registry/api@sha256:" + "b" * 64


def record(container: str, service: str, activation: str = ACT) -> dict[str, Any]:
    return {
        "Id": container,
        "Config": {
            "Image": IMAGE,
            "Labels": {
                "com.docker.compose.project": "sbam",
                "com.docker.compose.service": service,
                "com.docker.compose.oneoff": "False",
                "org.sbam.activation": activation,
                "org.sbam.generation": str(GEN),
            },
        },
        "State": {"Running": True, "Restarting": False, "Pid": 100, "Health": "healthy"},
    }


class FakeDocker:
    def __init__(self) -> None:
        self.cwd = Path("/opt/releases/r1")
        self.records: dict[str, dict[str, Any]] = {}
        self.fresh = {"c" * 64: record("c" * 64, "api")}
        self.commands: list[tuple[tuple[str, ...], dict[str, Any]]] = []
        self.fail_up = False
        self.fail_stop = False

    def inventory(self, project: str, deadline: float) -> dict[str, dict[str, Any]]:
        return deepcopy(self.records)

    def inspect(self, kind: str, target: str, deadline: float) -> dict[str, Any]:
        return deepcopy(self.records[target])

    def command(self, args: tuple[str, ...], deadline: float, *, environment: Any = None) -> bytes:
        self.commands.append((args, dict(environment or {})))
        if "up" in args:
            self.records = deepcopy(self.fresh)
            if self.fail_up:
                raise command.CommandError("command_deadline", cleanup_complete=True)
        elif args[:2] == ("container", "stop"):
            for container in args[2:]:
                if not self.fail_stop:
                    self.records[container]["State"]["Running"] = False
        return b""


def actuator(host: FakeDocker, *, previous: Any = None, verifier: Any = None) -> Any:
    release = runtime.ReleasePlan(
        "r1", "staging", ("core",), ("compose/compose.yaml",), {"SBAM_API_IMAGE": IMAGE}
    )
    plan = runtime.ConsumerPlan(("api",), ("api",), {"api": IMAGE}, {"api": 128}, GEN)
    return runtime.DockerActivation(
        host,
        release,
        plan,
        project="sbam",
        activation=ACT,
        release_dir=host.cwd,
        overlay=GEN / f"activation-{ACT}.json",
        previous={} if previous is None else previous,
        verifier=(lambda service, container, deadline: None) if verifier is None else verifier,
    )


def test_boot_owned_recreate_pinned_inputs_and_verify() -> None:
    host = FakeDocker()
    checked: list[str] = []
    adapter = actuator(
        host, verifier=lambda service, container, deadline: checked.append(container)
    )
    adapter.quiesce(100)
    adapter.recreate(100)
    adapter.verify(100)
    args, env = host.commands[0]
    assert args[:1] == ("compose",)
    assert "--force-recreate" in args and "--no-build" in args
    assert args[args.index("--pull") + 1] == "never"
    assert args[args.index("--env-file") + 1] == str(GEN / ".compose.env")
    assert env == {"SBAM_API_IMAGE": IMAGE, "SBAM_SECRETS_DIR": str(GEN)}
    assert checked == ["c" * 64]
    with pytest.raises(runtime.ActivationError):
        adapter.recreate(100)
    assert len(host.commands) == 1


def test_boot_previous_receipt_required_before_stop() -> None:
    host = FakeDocker()
    host.records = {"a" * 64: record("a" * 64, "api", "old")}
    with pytest.raises(runtime.ActivationError, match=r"^activation_unowned_previous_inventory$"):
        actuator(host).quiesce(100)
    assert host.commands == []
    adapter = actuator(host, previous={"api": "a" * 64})
    adapter.quiesce(100)
    assert host.commands[0][0] == ("container", "stop", "a" * 64)


def test_boot_stop_failure_prevents_recreation() -> None:
    host = FakeDocker()
    host.records = {"a" * 64: record("a" * 64, "api", "old")}
    host.fail_stop = True
    adapter = actuator(host, previous={"api": "a" * 64})
    with pytest.raises(runtime.ActivationError, match=r"^activation_previous_not_stopped$"):
        adapter.quiesce(100)
    with pytest.raises(runtime.ActivationError):
        adapter.recreate(100)


@pytest.mark.parametrize(
    "fault",
    ["project", "service", "generation", "activation", "oneoff", "image", "missing", "duplicate"],
)
def test_boot_wrong_new_inventory_never_verified(fault: str) -> None:
    host = FakeDocker()
    labels = host.fresh["c" * 64]["Config"]["Labels"]
    key = {
        "project": "com.docker.compose.project",
        "service": "com.docker.compose.service",
        "generation": "org.sbam.generation",
        "activation": "org.sbam.activation",
        "oneoff": "com.docker.compose.oneoff",
    }.get(fault)
    if key:
        labels[key] = "foreign"
    elif fault == "image":
        host.fresh["c" * 64]["Config"]["Image"] = "foreign"
    elif fault == "missing":
        host.fresh = {}
    else:
        host.fresh["d" * 64] = record("d" * 64, "api")
    adapter = actuator(host)
    adapter.quiesce(100)
    with pytest.raises(runtime.ActivationError):
        adapter.recreate(100)
    assert adapter.creation_uncertain


def test_boot_failed_cli_keeps_daemon_uncertainty_after_cleanup() -> None:
    host = FakeDocker()
    host.fail_up = True
    adapter = actuator(host)
    adapter.quiesce(100)
    with pytest.raises(command.CommandError):
        adapter.recreate(100)
    with pytest.raises(runtime.ActivationError, match=r"^activation_daemon_uncertain$"):
        adapter.stop_owned(100)
    assert host.records["c" * 64]["State"]["Running"] is False


def test_boot_cleanup_never_stops_foreign_activation() -> None:
    host = FakeDocker()
    adapter = actuator(host)
    adapter.quiesce(100)
    adapter.recreate(100)
    host.records["e" * 64] = record("e" * 64, "api", "foreign")
    with pytest.raises(runtime.ActivationError, match=r"^activation_foreign_or_live_previous$"):
        adapter.stop_owned(100)
    assert host.records["e" * 64]["State"]["Running"] is True
    assert host.commands[-1][0][-1] == "c" * 64


def test_boot_runtime_verifier_failure_propagates() -> None:
    host = FakeDocker()

    def refuse(service: str, container: str, deadline: float) -> None:
        raise runtime.ActivationError("activation_kernel_or_job_proof_missing")

    adapter = actuator(host, verifier=refuse)
    adapter.quiesce(100)
    adapter.recreate(100)
    with pytest.raises(runtime.ActivationError, match=r"^activation_kernel_or_job_proof_missing$"):
        adapter.verify(100)


def test_boot_inventory_replacement_during_verification_refused() -> None:
    host = FakeDocker()

    def replace(service: str, container: str, deadline: float) -> None:
        host.records = {"d" * 64: record("d" * 64, "api")}

    adapter = actuator(host, verifier=replace)
    adapter.quiesce(100)
    adapter.recreate(100)
    with pytest.raises(runtime.ActivationError, match=r"^activation_inventory_changed$"):
        adapter.verify(100)


def test_boot_readiness_health_may_mature_but_identity_must_not_change() -> None:
    host = FakeDocker()
    host.fresh["c" * 64]["State"]["Health"] = "starting"

    def healthy(service: str, container: str, deadline: float) -> None:
        host.records[container]["State"]["Health"] = "healthy"

    adapter = actuator(host, verifier=healthy)
    adapter.quiesce(100)
    adapter.recreate(100)
    adapter.verify(100)
    host.records["c" * 64]["State"]["Health"] = "unhealthy"
    adapter.verifier = lambda service, container, deadline: None
    with pytest.raises(runtime.ActivationError):
        adapter.verify(100)


def test_boot_bounded_redacted_inspect_transport() -> None:
    calls: list[Any] = []

    def runner(argv: tuple[str, ...], **kwargs: Any) -> Any:
        calls.append((argv, kwargs))
        return runtime.CommandResult(json.dumps({"Id": "a" * 64}).encode(), b"")

    host = runtime.LocalDocker(Path("/opt/release"), Path("/run/sbam/docker-client"), 200, runner)
    assert host.inspect("container", "a" * 64, 100)["Id"] == "a" * 64
    argv, params = calls[0]
    assert "--host=unix:///var/run/docker.sock" in argv
    assert params["output_limit"] == 1024 * 1024
    assert ".Config.Env" not in runtime.INSPECT
    assert ".Config.Cmd" not in runtime.INSPECT
    assert ".State.Health.Log" not in runtime.INSPECT
    with pytest.raises(runtime.ActivationError):
        host.inspect("container", "--all", 100)
