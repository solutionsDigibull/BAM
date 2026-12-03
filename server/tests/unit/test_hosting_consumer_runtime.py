"""RUNTIME-T01..T05: synthetic local daemon/kernel records; no Docker or secrets."""

import importlib
import json
import subprocess
import sys
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
runtime = importlib.import_module("consumer_runtime")
policy = importlib.import_module("boot_policy")
CID, IMAGE_ID, ACTIVATION = "a" * 64, "sha256:" + "b" * 64, "c" * 32
IMAGE = "registry.test/sbam/api@sha256:" + "d" * 64
GEN = Path("/run/sbam/v5-" + "e" * 32)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(runtime.os, "geteuid", lambda: 0)
    plan = policy.ConsumerPlan(("api",), ("api",), {"api": IMAGE}, {"api": 1024}, GEN)
    record = {
        "Id": CID,
        "Image": IMAGE_ID,
        "State": {
            "Pid": 1234,
            "Running": True,
            "Restarting": False,
            "Dead": False,
            "Status": "running",
            "Paused": False,
        },
        "Config": {
            "Image": IMAGE,
            "Env": ["DO_NOT_LOG=synthetic-private"],
            "Labels": {
                "com.docker.compose.project": "fixture",
                "com.docker.compose.service": "api",
                "com.docker.compose.oneoff": "False",
                "org.sbam.activation": ACTIVATION,
                "org.sbam.generation": str(GEN),
            },
        },
        "HostConfig": {"Memory": 1024, "MemorySwap": 1024, "GroupAdd": ["41000"]},
        "Mounts": [
            {
                "Type": "bind",
                "Source": str(GEN / "password"),
                "Destination": "/run/secrets/password",
                "RW": False,
            }
        ],
    }
    group = f"/system.slice/docker-{CID}.scope"
    files = {
        "/proc/1234/cgroup": f"0::{group}\n",
        "/proc/1234/status": "Uid:\t10001\t10001\t10001\t10001\nGroups:\t10001 41000\n",
        f"/sys/fs/cgroup{group}/memory.max": "1024\n",
        f"/sys/fs/cgroup{group}/memory.swap.max": "0\n",
        f"/sys/fs/cgroup{group}/memory.swap.current": "0\n",
    }

    class Host:
        def __init__(self) -> None:
            self.record, self.files = record, files
            self.after: Any = None
            self.stamps = iter(["123", "123"])
            self.container_reads = 0

        def inspect(self, kind: str, target: str, deadline: float) -> dict[str, Any]:
            if kind == "image":
                assert target == IMAGE
                return {"Id": IMAGE_ID}
            assert kind == "container" and target == CID
            self.container_reads += 1
            return deepcopy(
                self.after if self.container_reads > 1 and self.after is not None else record
            )

        def read(self, path: Path) -> str:
            return files[str(path)]

        def stamp(self, pid: int) -> str:
            assert pid == 1234
            return next(self.stamps)

    host = Host()

    def check(clock: Any = lambda: 10, **kwargs: Any) -> Any:
        return runtime.check_reader(
            plan,
            "api",
            "fixture",
            ACTIVATION,
            CID,
            {"/run/secrets/password": GEN / "password"},
            20,
            host=host,
            clock=clock,
            **kwargs,
        )

    return host, check


def test_runtime_t01_complete_live_reader(world: Any) -> None:
    _, check = world
    assert check()["swap_max"] == 0


@pytest.mark.parametrize("field,value", [("Id", "f" * 64), ("Image", "sha256:" + "f" * 64)])
def test_runtime_t02_wrong_image_or_id(world: Any, field: str, value: str) -> None:
    host, check = world
    host.record[field] = value
    with pytest.raises(runtime.RuntimeCheckError):
        check()


@pytest.mark.parametrize(
    "name",
    [
        "com.docker.compose.project",
        "com.docker.compose.service",
        "org.sbam.activation",
        "org.sbam.generation",
        "com.docker.compose.oneoff",
    ],
)
def test_runtime_t02_wrong_ownership(world: Any, name: str) -> None:
    host, check = world
    host.record["Config"]["Labels"][name] = "wrong"
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_identity$"):
        check()


@pytest.mark.parametrize(
    "name,value", [("Running", False), ("Restarting", True), ("Pid", True), ("Status", "exited")]
)
def test_runtime_t02_not_live(world: Any, name: str, value: Any) -> None:
    host, check = world
    host.record["State"][name] = value
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_identity$"):
        check()


@pytest.mark.parametrize(
    "file,value",
    [
        ("memory.max", "max"),
        ("memory.max", "2048"),
        ("memory.swap.max", "max"),
        ("memory.swap.max", "1"),
        ("memory.swap.current", "1"),
    ],
)
def test_runtime_t03_kernel_refuses_correct_inspect(world: Any, file: str, value: str) -> None:
    host, check = world
    host.files[f"/sys/fs/cgroup/system.slice/docker-{CID}.scope/{file}"] = value
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_kernel_limits$"):
        check()


@pytest.mark.parametrize(
    "field,value",
    [
        ("RW", True),
        ("Type", "volume"),
        ("Source", str(GEN.parent / "old" / "password")),
        ("Source", str(GEN)),
        ("Destination", "/run/secrets/other"),
    ],
)
def test_runtime_t04_wrong_mount(world: Any, field: str, value: Any) -> None:
    host, check = world
    host.record["Mounts"][0][field] = value
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_mounts$"):
        check()


@pytest.mark.parametrize(
    "source,target",
    [("/", "/host"), (str(GEN / ".compose.env"), "/settings"), (str(GEN), "/generation")],
)
def test_runtime_t04_extra_bind(world: Any, source: str, target: str) -> None:
    host, check = world
    host.record["Mounts"].append(
        {"Type": "bind", "Source": source, "Destination": target, "RW": False}
    )
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_mounts$"):
        check()


def test_runtime_t02_replaced_process(world: Any) -> None:
    host, check = world
    host.stamps = iter(["123", "124"])
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_process_changed$"):
        check()


def test_runtime_t02_paused_during_check(world: Any) -> None:
    host, check = world
    host.after = deepcopy(host.record)
    host.after["State"]["Paused"] = True
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_process_changed$"):
        check()


def test_runtime_t05_private_error_masked(world: Any) -> None:
    host, check = world

    def fail(*args: Any) -> Any:
        raise OSError("synthetic-private")

    host.inspect = fail
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_probe_failed$") as error:
        check()
    assert "synthetic-private" not in str(error.value)


def test_runtime_t05_transport_is_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    def inspect(args: list[str], **kwargs: Any) -> Any:
        assert args[:4] == [
            "/usr/bin/docker",
            "--host=unix:///var/run/docker.sock",
            "--config=/run/sbam/docker-client",
            "container",
        ]
        assert args[4:6] == ["inspect", "--format"] and args[-1] == CID
        assert "Env" not in args[6] and "Health" not in args[6]
        assert 0 < kwargs["timeout"] <= 3
        assert kwargs["stderr"] == subprocess.DEVNULL
        return type("Result", (), {"stdout": json.dumps({"Id": CID}).encode()})()

    monkeypatch.setattr(runtime.subprocess, "run", inspect)
    assert runtime.DockerHost().inspect("container", CID, time.monotonic() + 10)["Id"] == CID
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_invalid_input$"):
        runtime.DockerHost().inspect("run", CID, time.monotonic() + 10)


@pytest.mark.parametrize("times", [[20], [float("nan")], [10, 9], [10, 20], [10, float("inf")]])
def test_runtime_t05_total_deadline(world: Any, times: list[float]) -> None:
    _, check = world
    values = iter(times)
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_deadline$"):
        check(clock=lambda: next(values))


@pytest.mark.parametrize("field,value", [("MemorySwap", 0), ("Memory", True), ("GroupAdd", [])])
def test_runtime_t04_reader_configuration(world: Any, field: str, value: Any) -> None:
    host, check = world
    host.record["HostConfig"][field] = value
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_limits$"):
        check()


def test_runtime_t03_wrong_cgroup(world: Any) -> None:
    host, check = world
    host.files["/proc/1234/cgroup"] = "0::/system.slice/unrelated.service\n"
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_cgroup$"):
        check()


def test_runtime_t02_already_paused(world: Any) -> None:
    host, check = world
    host.record["State"]["Paused"] = True
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_identity$"):
        check()


def test_runtime_t05_final_kernel_read_deadline(world: Any) -> None:
    host, check = world
    now = [10]
    original = host.stamp

    def delayed(pid: int) -> str:
        value = original(pid)
        if host.container_reads == 2:
            now[0] = 21
        return str(value)

    host.stamp = delayed
    with pytest.raises(runtime.RuntimeCheckError, match=r"^runtime_deadline$"):
        check(clock=lambda: now[0])
