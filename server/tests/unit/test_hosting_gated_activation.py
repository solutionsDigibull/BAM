"""Gated migration/daemon sequencing with synthetic Docker and verifier observations."""

import importlib
import os
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
gated = importlib.import_module("gated_activation")
docker = importlib.import_module("docker_activation")
IMAGE = "registry/api@sha256:" + "a" * 64
GEN = Path("/run/sbam/v3-" + "c" * 32)
ACT = "f" * 32


def specs() -> Any:
    return {
        "migrate": gated.ServiceStart("job", ("/bin/migrate",), 10001, 10001, {}),
        "api": gated.ServiceStart(
            "daemon",
            ("/bin/api",),
            10001,
            10001,
            {"migrate": "service_completed_successfully"},
            readiness=("/bin/ready",),
        ),
        "proxy": gated.ServiceStart(
            "daemon",
            ("/bin/proxy",),
            10001,
            10001,
            {"api": "service_healthy"},
            ingress=True,
            readiness=("/bin/ready",),
        ),
    }


class Host:
    def __init__(self) -> None:
        self.cwd = Path("/opt/release")
        self.records: dict[str, Any] = {}
        self.calls: list[Any] = []
        self.names = {"api": "a" * 64, "migrate": "b" * 64, "proxy": "c" * 64}
        self.bad_exit = False
        self.mutate_job = False

    def command(self, args: tuple[str, ...], deadline: float, **kwargs: Any) -> bytes:
        self.calls.append(args)
        if "create" in args:
            for name, container in self.names.items():
                self.records[container] = {
                    "Id": container,
                    "Image": "sha256:" + "d" * 64,
                    "Config": {
                        "Image": IMAGE,
                        "Labels": {
                            "com.docker.compose.project": "sbam",
                            "com.docker.compose.service": name,
                            "com.docker.compose.oneoff": "False",
                            "org.sbam.activation": ACT,
                            "org.sbam.generation": str(GEN),
                        },
                    },
                    "State": {
                        "Pid": 0,
                        "Status": "created",
                        "Running": False,
                        "Restarting": False,
                        "Dead": False,
                        "Paused": False,
                        "OOMKilled": False,
                        "ExitCode": 0,
                        "Health": None,
                    },
                }
        elif args[:2] == ("container", "start"):
            self.records[args[-1]]["State"].update(
                Running=True, Status="running", Pid=200, Health="starting"
            )
        return b""

    def inventory(self, project: str, deadline: float) -> Any:
        return deepcopy(self.records)

    def inspect(self, kind: str, target: str, deadline: float) -> Any:
        return deepcopy(self.records[target])


class Verifier:
    def __init__(self, host: Host) -> None:
        self.host = host
        self.bad_kernel = False
        self.checked: list[str] = []

    def verify_held(self, name: str, container: str, deadline: float) -> Any:
        if self.bad_kernel:
            raise docker.ActivationError("kernel_proof_failed")
        self.checked.append(name)
        return gated.HeldProof(
            name,
            container,
            "sha256:" + "d" * 64,
            200,
            "123",
            gated.metadata_digest(self.host.records[container]),
            10001,
            10001,
        )

    def verify_released(self, name: str, container: str, deadline: float) -> Any:
        assert self.host.records[container]["State"]["Health"] == "healthy"
        return self.verify_held(name, container, deadline)


class Gates:
    activation = ACT

    def __init__(self, host: Host) -> None:
        self.host = host
        self.released: list[str] = []

    def entered(self, name: str) -> bool:
        return True

    def release(self, name: str, verify: Any, deadline: float) -> None:
        verify()
        self.released.append(name)
        row = self.host.records[self.host.names[name]]
        if name == "migrate":
            row["State"].update(
                Running=False,
                Status="exited",
                Pid=0,
                ExitCode=7 if self.host.bad_exit else 0,
            )
            if self.host.mutate_job:
                row["Config"]["Image"] = "foreign"
        else:
            row["State"]["Health"] = "healthy"


def lifecycle() -> Any:
    host = Host()
    verifier = Verifier(host)
    gates = Gates(host)
    release = docker.ReleasePlan(
        "r1", "staging", ("core",), ("compose/compose.yaml",), {"SBAM_API_IMAGE": IMAGE}
    )
    plan = docker.ConsumerPlan(tuple(host.names), (), dict.fromkeys(host.names, IMAGE), {}, GEN)
    actuator = docker.DockerActivation(
        host,
        release,
        plan,
        project="sbam",
        activation=ACT,
        release_dir=host.cwd,
        overlay=GEN / f"activation-{ACT}.json",
        previous={},
        verifier=verifier,
    )
    persisted: list[Any] = []
    driver = gated.GatedActivation(actuator, gates, specs(), verifier, persisted.append)
    actuator.quiesce(10**12)
    return host, verifier, gates, driver, persisted


def test_gated_job_attested_before_execution_and_dependency_daemons_start_last() -> None:
    host, verifier, gates, driver, persisted = lifecycle()
    driver.recreate(10**12)
    driver.verify(10**12)
    assert gates.released == ["migrate", "api", "proxy"]
    assert set(verifier.checked) == set(gates.released)
    assert "create" in host.calls[0] and "up" not in host.calls[0]
    assert isinstance(persisted[0], gated.HeldProof)
    assert isinstance(persisted[1], gated.CompletedJob)
    assert set(driver.completed) == {"migrate"}


def test_gated_kernel_failure_never_releases_any_command() -> None:
    host, verifier, gates, driver, _ = lifecycle()
    verifier.bad_kernel = True
    with pytest.raises(docker.ActivationError, match=r"^kernel_proof_failed$"):
        driver.recreate(10**12)
    assert gates.released == []
    assert not any(args[-1] == host.names["api"] for args in host.calls)


@pytest.mark.parametrize("fault", ["bad_exit", "mutate_job"])
def test_gated_job_failure_or_replacement_blocks_dependent_api(fault: str) -> None:
    host, _, gates, driver, _ = lifecycle()
    setattr(host, fault, True)
    with pytest.raises(docker.ActivationError):
        driver.recreate(10**12)
    assert gates.released == ["migrate"]
    assert driver.completed == {}


def test_gated_missing_persisted_preproof_never_releases() -> None:
    _, _, gates, driver, _ = lifecycle()

    def fail(proof: Any) -> None:
        raise OSError("private-store-detail")

    driver.persist = fail
    with pytest.raises(OSError):
        driver.recreate(10**12)
    assert gates.released == []


def test_gated_completed_job_is_revalidated_at_final_verification() -> None:
    host, _, _, driver, _ = lifecycle()
    driver.recreate(10**12)
    host.records[host.names["migrate"]]["State"]["ExitCode"] = 4
    with pytest.raises(docker.ActivationError, match=r"^activation_job_unverified$"):
        driver.verify(10**12)


@pytest.mark.parametrize("fault", ["cycle", "missing", "wrong_kind", "ingress_dependency"])
def test_gated_dependency_policy_faults(fault: str) -> None:
    services = specs()
    if fault == "cycle":
        services["migrate"] = gated.ServiceStart(
            "job", ("/bin/migrate",), 10001, 10001, {"api": "service_started"}
        )
    elif fault == "missing":
        services.pop("migrate")
    elif fault == "wrong_kind":
        services["migrate"] = gated.ServiceStart(
            "daemon", ("/bin/migrate",), 10001, 10001, {}, readiness=("/bin/ready",)
        )
    else:
        services["api"] = gated.ServiceStart(
            "daemon",
            ("/bin/api",),
            10001,
            10001,
            {"proxy": "service_started"},
            readiness=("/bin/ready",),
        )
    with pytest.raises(docker.ActivationError):
        gated.startup_order(services)


def test_gated_overlay_uses_strict_capability_command_overrides(tmp_path: Path) -> None:
    uid, gid = os.getuid(), os.getgid()  # a foreign uid needs root; CI runs unprivileged
    root = tmp_path / "gates"
    root.mkdir(mode=0o700)
    manager = importlib.import_module("activation_gate").ActivationGates(root, ACT)
    service = gated.ServiceStart("job", ("/bin/echo", "private-value"), uid, gid, {})
    manager.prepare("migrate", uid, gid)
    try:
        raw = gated.render_gated_overlay(
            b'{"services":{"migrate":{"restart":"no"}},"secrets":{}}',
            {"migrate": service},
            manager,
            GEN,
        ).decode()
        assert '"cap_add": !override []' in raw
        assert '"command": !override []' in raw
        assert '"org.sbam.generation":"' + str(GEN) in raw
        assert "private-value" not in repr(service)
    finally:
        manager.close_all()


def test_completed_job_restart_cannot_reuse_preexecution_evidence() -> None:
    host, _, _, driver, _ = lifecycle()
    driver.recreate(10**12)
    host.records[host.names["migrate"]]["State"]["StartedAt"] = "2026-12-04T00:00:01Z"
    with pytest.raises(docker.ActivationError, match=r"^activation_job_unverified$"):
        driver.verify(10**12)


def test_uncertain_readiness_exec_retains_daemon_cleanup_ownership() -> None:
    host, _, _, driver, _ = lifecycle()
    original = host.command

    def command(args: tuple[str, ...], deadline: float, **kwargs: Any) -> bytes:
        if args[0] == "exec":
            raise docker.ActivationError("synthetic_exec_uncertain")
        return cast(bytes, original(args, deadline, **kwargs))

    host.command = command
    with pytest.raises(docker.ActivationError, match=r"^synthetic_exec_uncertain$"):
        driver.recreate(10**12)
    assert driver.actuator.creation_uncertain
