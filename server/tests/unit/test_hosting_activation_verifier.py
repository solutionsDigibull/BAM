"""Integrated verifier faults with synthetic Docker/proc observations; no credentials."""

import importlib
import json
import sys
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
verify = importlib.import_module("activation_verifier")
iso = importlib.import_module("runtime_isolation")
command = importlib.import_module("owned_command")
controller = importlib.import_module("boot_controller")
docker = importlib.import_module("docker_activation")
GEN = Path("/run/sbam/v2-" + "a" * 32)
CID, ACT = "c" * 64, "f" * 32
IMAGE, IMAGE_ID = "registry/api@sha256:" + "b" * 64, "sha256:" + "d" * 64


class Host:
    def __init__(self) -> None:
        self.cwd, self.cleanup_deadline = Path("/opt/release"), 200.0
        self.commands: list[Any] = []
        self.probes: list[Any] = []
        self.stamp_value = "123"
        self.status = {
            "Uid": "10001 10001 10001 10001",
            "Gid": "10001 10001 10001 10001",
            "Groups": "10001 41000",
            "NoNewPrivs": "1",
            "CapEff": "0",
            "CapPrm": "0",
            "CapAmb": "0",
            "CapBnd": "0",
            "Seccomp": "2",
        }
        self.row: dict[str, Any] = {
            "Id": CID,
            "Image": IMAGE_ID,
            "Config": {
                "Image": IMAGE,
                "Labels": {
                    "com.docker.compose.project": "sbam",
                    "com.docker.compose.service": "api",
                    "com.docker.compose.oneoff": "False",
                    "org.sbam.activation": ACT,
                    "org.sbam.generation": str(GEN),
                },
            },
            "State": {
                "Pid": 100,
                "Running": True,
                "Restarting": False,
                "Paused": False,
                "Dead": False,
                "Status": "running",
                "Health": "healthy",
            },
            "HostConfig": {
                "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
                "Privileged": False,
                "CapDrop": ["ALL"],
                "CapAdd": None,
                "Devices": [],
                "DeviceRequests": None,
                "DeviceCgroupRules": None,
                "VolumesFrom": None,
                "SecurityOpt": ["no-new-privileges:true"],
                "ReadonlyRootfs": True,
                "PidMode": "",
                "UTSMode": "",
                "UsernsMode": "",
                "IpcMode": "private",
                "CgroupnsMode": "private",
                "NetworkMode": "sbam_internal",
            },
            "Mounts": [
                {
                    "Type": "bind",
                    "Source": str(GEN / "key"),
                    "Destination": "/run/secrets/key",
                    "RW": False,
                    "Propagation": "rprivate",
                }
            ],
        }
        self.volume: dict[str, Any] = {
            "Name": "sbam_data",
            "Driver": "local",
            "Scope": "local",
            "Options": None,
            "Mountpoint": "/var/lib/docker/volumes/sbam_data/_data",
            "Project": "sbam",
        }

    def inspect(self, kind: str, target: str, deadline: float) -> Any:
        return {"Id": IMAGE_ID} if kind == "image" else deepcopy(self.row)

    def read(self, path: Path) -> str:
        assert str(path) == "/proc/100/status"
        return "\n".join(f"{k}: {v}" for k, v in self.status.items()) + "\n"

    def stamp(self, pid: int) -> str:
        return self.stamp_value

    def command(self, args: tuple[str, ...], deadline: float) -> bytes:
        self.commands.append(args)
        return json.dumps(self.volume).encode() if args[:2] == ("volume", "inspect") else b""

    def runner(self, argv: tuple[str, ...], **kwargs: Any) -> Any:
        self.probes.append((argv, kwargs))
        return command.CommandResult(b"", b"")


def verifier(host: Host, monkeypatch: pytest.MonkeyPatch, *, reader: bool = True) -> Any:
    def reader_check(*args: Any, **kwargs: Any) -> None:
        assert kwargs["host"] is host

    monkeypatch.setattr(verify, "check_reader", reader_check)
    plan = verify.ConsumerPlan(
        ("api",),
        ("api",) if reader else (),
        {"api": IMAGE},
        {"api": 128} if reader else {},
        GEN,
    )
    mounts = [iso.ApprovedMount("bind", str(GEN / "key"), "/run/secrets/key", True, "rprivate")]
    if len(host.row["Mounts"]) == 2:
        mounts.append(iso.ApprovedMount("volume", "sbam_data", "/data", False))
    return verify.RunningVerifier(
        host,
        plan,
        project="sbam",
        activation=ACT,
        isolation={"api": iso.IsolationPlan(tuple(mounts), "sbam_internal", True)},
        bindings={"api": {"/run/secrets/key": GEN / "key"}} if reader else {},
        clock=lambda: 1.0,
    )


def test_running_verifier_permissions_without_secret_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = Host()
    verifier(host, monkeypatch)("api", CID, 100)
    assert host.commands[0][:3] == ("exec", "--user", "10001:10001")
    assert "exec 3<" in host.commands[0][-4]
    argv, params = host.probes[0]
    assert argv[0] == "/usr/bin/setpriv" and "--clear-groups" in argv
    assert argv[-1] == str(GEN / "key")
    assert params["output_limit"] == 4096


@pytest.mark.parametrize(
    "field,value",
    [
        ("NoNewPrivs", "0"),
        ("CapEff", "1"),
        ("CapPrm", "1"),
        ("CapAmb", "1"),
        ("CapBnd", "1"),
        ("Seccomp", "0"),
    ],
)
def test_running_verifier_effective_privileges_refused(
    monkeypatch: pytest.MonkeyPatch, field: str, value: str
) -> None:
    host = Host()
    host.status[field] = value
    with pytest.raises(verify.ActivationError, match=r"^activation_process_privilege$"):
        verifier(host, monkeypatch)("api", CID, 100)
    assert not host.probes


@pytest.mark.parametrize(
    "field,value",
    [
        ("Health", "unhealthy"),
        ("Running", False),
        ("Dead", True),
        ("Paused", True),
        ("Restarting", True),
        ("Status", "exited"),
    ],
)
def test_running_verifier_health_and_completed_job_are_not_proof(
    monkeypatch: pytest.MonkeyPatch, field: str, value: Any
) -> None:
    host = Host()
    host.row["State"][field] = value
    with pytest.raises(verify.ActivationError):
        verifier(host, monkeypatch)("api", CID, 100)


def test_running_verifier_nonreader_cannot_receive_secret_mount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(verify.ActivationError, match=r"^activation_nonreader_secret_mount$"):
        verifier(Host(), monkeypatch, reader=False)("api", CID, 100)


@pytest.mark.parametrize(
    "field,value",
    [
        ("Options", {"device": "/foreign"}),
        ("Project", "foreign"),
        ("Mountpoint", "/foreign"),
        ("Driver", "nfs"),
    ],
)
def test_running_verifier_volume_identity_and_backing_options(
    monkeypatch: pytest.MonkeyPatch, field: str, value: Any
) -> None:
    host = Host()
    host.row["Mounts"].append(
        {
            "Type": "volume",
            "Name": "sbam_data",
            "Driver": "local",
            "Source": host.volume["Mountpoint"],
            "Destination": "/data",
            "RW": True,
        }
    )
    host.volume[field] = value
    with pytest.raises(verify.ActivationError, match=r"^activation_volume_provenance$"):
        verifier(host, monkeypatch)("api", CID, 100)


def test_running_verifier_lost_process_during_probe_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = Host()

    def swap(*args: Any, **kwargs: Any) -> Any:
        host.stamp_value = "456"
        return command.CommandResult(b"", b"")

    monkeypatch.setattr(host, "runner", swap)
    with pytest.raises(verify.ActivationError, match=r"^activation_verifier_changed$"):
        verifier(host, monkeypatch)("api", CID, 100)


@pytest.mark.parametrize("clock", [float("nan"), float("inf"), 1.0])
def test_running_verifier_clock_faults_refused(
    monkeypatch: pytest.MonkeyPatch, clock: float
) -> None:
    check = verifier(Host(), monkeypatch)
    check.last = 2.0
    check.clock = lambda: clock
    with pytest.raises(verify.ActivationError, match=r"^activation_verifier_deadline$"):
        check("api", CID, 100)


@pytest.mark.parametrize("capability,expected", [("0", "READY"), ("1", "FAILED")])
def test_controller_actuator_and_verifier_fail_closed_together(
    monkeypatch: pytest.MonkeyPatch, capability: str, expected: str
) -> None:
    class LifecycleHost(Host):
        def __init__(self) -> None:
            super().__init__()
            self.active = False

        def inventory(self, project: str, deadline: float) -> Any:
            return {CID: deepcopy(self.row)} if self.active else {}

        def command(
            self, args: tuple[str, ...], deadline: float, *, environment: Any = None
        ) -> bytes:
            if "up" in args:
                self.active = True
            elif args[:2] == ("container", "stop"):
                self.row["State"]["Running"] = False
            return super().command(args, deadline)

    host = LifecycleHost()
    host.status["CapEff"] = capability
    check = verifier(host, monkeypatch)
    release = docker.ReleasePlan(
        "r1", "staging", ("core",), ("compose/compose.yaml",), {"SBAM_API_IMAGE": IMAGE}
    )
    actuator = docker.DockerActivation(
        host,
        release,
        check.plan,
        project="sbam",
        activation=ACT,
        release_dir=host.cwd,
        overlay=GEN / f"activation-{ACT}.json",
        previous={},
        verifier=check,
    )

    class Adapter:
        ready_written = False

        def lock(self) -> Any:
            return nullcontext()

        def invalidate(self, deadline: float) -> None:
            self.ready_written = False

        def preflight(self, deadline: float) -> Any:
            return release

        def stage(self, selected: Any, deadline: float) -> Any:
            return controller.Publication(2, GEN)

        def plan(self, selected: Any, publication: Any, deadline: float) -> Any:
            return check.plan

        def quiesce(self, activation: Any, deadline: float) -> None:
            actuator.quiesce(deadline)

        def recreate(self, activation: Any, deadline: float) -> None:
            actuator.recreate(deadline)

        def verify(self, activation: Any, deadline: float) -> None:
            actuator.verify(deadline)

        def ready(self, activation: Any, deadline: float) -> None:
            self.ready_written = True

        def stop_owned(self, activation: Any, deadline: float) -> None:
            actuator.stop_owned(deadline)

        def record_failure(self, outcome: Any, deadline: float) -> None:
            assert outcome.state == "FAILED"

    adapter = Adapter()
    outcome = controller.activate(adapter, timeout=5, cleanup_budget=1)
    assert outcome.state == expected
    assert adapter.ready_written is (expected == "READY")
    assert outcome.staged.generation == GEN
    if expected == "FAILED":
        assert host.row["State"]["Running"] is False


def held_verifier(host: Host, monkeypatch: pytest.MonkeyPatch) -> Any:
    result = verifier(host, monkeypatch)
    host.row["Config"]["Healthcheck"] = {"Test": ["NONE"]}
    host.row["State"]["Health"] = None
    host.row["State"]["StartedAt"] = "2026-12-04T00:00:00Z"
    mounts = list(result.isolation["api"].mounts)
    for source, target, readonly in (
        ("/opt/sbam/hosting/activation-gate.sh", "/sbam/activation-gate.sh", True),
        (f"/run/sbam-gates/{ACT}/api", "/sbam/activation-control", False),
    ):
        mounts.append(iso.ApprovedMount("bind", source, target, readonly, "rprivate"))
        host.row["Mounts"].append(
            {
                "Type": "bind",
                "Source": source,
                "Destination": target,
                "RW": not readonly,
                "Propagation": "rprivate",
            }
        )
    result.isolation["api"] = iso.IsolationPlan(tuple(mounts), "sbam_internal", True)
    original = host.read

    def read(path: Path) -> str:
        if path.name == "cmdline":
            return f"/bin/sh\0/sbam/activation-gate.sh\0/sbam/activation-control\0{ACT}\0/bin/app\0"
        return original(path)

    monkeypatch.setattr(host, "read", read)
    return result


def test_held_proof_binds_kernel_identity_before_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = Host()
    check = held_verifier(host, monkeypatch)
    proof = check.verify_held("api", CID, 100)
    assert proof.uid == proof.gid == 10001 and proof.container == CID
    assert proof.container_started_at == host.row["State"]["StartedAt"]
    assert proof.start_stamp == "123" and proof.metadata_sha256 == verify.metadata_digest(host.row)
    check.verify_released("api", CID, 100)


@pytest.mark.parametrize("fault", ["healthcheck", "health_running", "root", "wrong_shell"])
def test_held_proof_refuses_prebarrier_execution_paths(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    host = Host()
    check = held_verifier(host, monkeypatch)
    if fault == "healthcheck":
        host.row["Config"]["Healthcheck"] = {"Test": []}
    elif fault == "health_running":
        host.row["State"]["Health"] = "starting"
    elif fault == "root":
        host.status["Uid"] = "0 0 0 0"
    else:
        original = host.read
        monkeypatch.setattr(
            host,
            "read",
            lambda path: ("/bin/application\0" if path.name == "cmdline" else original(path)),
        )
    with pytest.raises(docker.ActivationError):
        check.verify_held("api", CID, 100)


def test_actual_held_proof_can_validate_completed_job(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connect the real proof producer to the terminal validator (synthetic observations)."""
    host = Host()
    check = held_verifier(host, monkeypatch)
    proof = check.verify_held("api", CID, 100)
    lifecycle = importlib.import_module("gated_activation")
    driver = lifecycle.GatedActivation.__new__(lifecycle.GatedActivation)
    driver.proofs = {"api": proof}
    terminal = deepcopy(host.row)
    terminal["State"].update(Running=False, Status="exited", Pid=0, ExitCode=0, OOMKilled=False)
    driver._job_terminal("api", terminal)
    terminal["State"]["StartedAt"] = "2026-12-04T00:00:01Z"
    with pytest.raises(docker.ActivationError, match=r"^activation_job_unverified$"):
        driver._job_terminal("api", terminal)
