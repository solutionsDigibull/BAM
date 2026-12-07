"""Read-only Linux-host verification of one live reader; not whole-stack readiness."""

import json
import math
import os
import re
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from boot_policy import ConsumerPlan


class RuntimeCheckError(ValueError):
    """Fixed codes only; inspect metadata may contain credentials."""


LABELS = (
    "com.docker.compose.project",
    "com.docker.compose.service",
    "com.docker.compose.oneoff",
    "org.sbam.activation",
    "org.sbam.generation",
)
CONTAINER_FORMAT = (
    '{"Id":{{json .Id}},"Image":{{json .Image}},'
    '"State":{"Pid":{{json .State.Pid}},"Running":{{json .State.Running}},'
    '"Restarting":{{json .State.Restarting}},"Dead":{{json .State.Dead}},'
    '"Status":{{json .State.Status}},"Paused":{{json .State.Paused}}},'
    '"Config":{"Image":{{json .Config.Image}},"Labels":{'
    + ",".join(
        json.dumps(label) + ":{{json (index .Config.Labels " + json.dumps(label) + ")}}"
        for label in LABELS
    )
    + '}},"HostConfig":{"Memory":{{json .HostConfig.Memory}},'
    '"MemorySwap":{{json .HostConfig.MemorySwap}},"GroupAdd":{{json .HostConfig.GroupAdd}}},'
    '"Mounts":{{json .Mounts}}}'
)


class DockerHost:
    def inspect(self, kind: str, target: str, deadline: float) -> dict[str, Any]:
        if kind not in {"container", "image"}:
            raise RuntimeCheckError("runtime_invalid_input")
        remaining = deadline - time.monotonic()
        if not math.isfinite(remaining) or remaining <= 0:
            raise RuntimeCheckError("runtime_deadline")
        result = subprocess.run(
            [
                "/usr/bin/docker",
                "--host=unix:///var/run/docker.sock",
                "--config=/run/sbam/docker-client",
                kind,
                "inspect",
                "--format",
                CONTAINER_FORMAT if kind == "container" else '{"Id":{{json .Id}}}',
                target,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=min(3, remaining),
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )
        if len(result.stdout) > 1024 * 1024:
            raise RuntimeCheckError("runtime_response_size")
        row = json.loads(result.stdout)
        if not isinstance(row, dict):
            raise RuntimeCheckError("runtime_invalid_inspect")
        return dict(row)

    def read(self, path: Path) -> str:
        with path.open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise RuntimeCheckError("runtime_kernel_size")
        return raw.decode()

    def stamp(self, pid: int) -> str:
        fields = self.read(Path(f"/proc/{pid}/stat")).rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            raise RuntimeCheckError("runtime_process")
        return fields[19]


def object_map(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RuntimeCheckError("runtime_invalid_inspect")
    return value


def check_reader(
    plan: ConsumerPlan,
    service: str,
    project: str,
    activation: str,
    container: str,
    bindings: Mapping[str, Path],
    deadline: float,
    *,
    host: DockerHost | None = None,
    clock: Callable[[], float] = time.monotonic,
    reader_gid: int = 41000,
) -> dict[str, str | int]:
    """Caller owns activation lock, trusted policy/model/bindings and readiness lifecycle."""
    try:
        return _check(
            plan,
            service,
            project,
            activation,
            container,
            dict(bindings),
            deadline,
            host or DockerHost(),
            clock,
            reader_gid,
        )
    except RuntimeCheckError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError):
        raise RuntimeCheckError("runtime_probe_failed") from None


def _check(
    plan: ConsumerPlan,
    service: str,
    project: str,
    activation: str,
    container: str,
    bindings: dict[str, Path],
    deadline: float,
    host: DockerHost,
    clock: Callable[[], float],
    reader_gid: int,
) -> dict[str, str | int]:
    start = clock()
    if (
        type(start) not in (int, float)
        or type(deadline) not in (int, float)
        or not math.isfinite(start)
        or not math.isfinite(deadline)
        or start >= deadline
    ):
        raise RuntimeCheckError("runtime_deadline")
    if (
        os.geteuid() != 0
        or service not in plan.readers
        or plan.generation.parent != Path("/run/sbam")
        or re.fullmatch(r"v[1-9][0-9]*-[0-9a-f]{32}", plan.generation.name) is None
        or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project) is None
        or re.fullmatch(r"[0-9a-f]{32}", activation) is None
        or re.fullmatch(r"[0-9a-f]{64}", container) is None
        or type(reader_gid) is not int
        or not 0 < reader_gid < 2**32 - 1
        or not bindings
        or len(bindings) > 128
        or any(
            not isinstance(p, Path)
            or p.parent != plan.generation
            or re.fullmatch(r"[a-z][a-z0-9_]*", p.name) is None
            or Path(t).parent != Path("/run/secrets")
            for t, p in bindings.items()
        )
    ):
        raise RuntimeCheckError("runtime_invalid_input")
    image, limit = plan.images[service], plan.memory[service]
    if (
        re.fullmatch(r"[a-z0-9./:_-]+@sha256:[0-9a-f]{64}", image) is None
        or type(limit) is not int
        or limit <= 0
    ):
        raise RuntimeCheckError("runtime_invalid_input")
    actual = host.inspect("container", container, deadline)
    state, config = object_map(actual.get("State")), object_map(actual.get("Config"))
    labels, settings = object_map(config.get("Labels")), object_map(actual.get("HostConfig"))
    pid = state.get("Pid")
    if (
        actual.get("Id") != container
        or state.get("Running") is not True
        or state.get("Restarting") is not False
        or state.get("Dead") is not False
        or state.get("Paused") is not False
        or state.get("Status") != "running"
        or type(pid) is not int
        or pid <= 1
        or labels.get("com.docker.compose.project") != project
        or labels.get("com.docker.compose.service") != service
        or labels.get("com.docker.compose.oneoff") not in {"False", "false"}
        or labels.get("org.sbam.activation") != activation
        or labels.get("org.sbam.generation") != str(plan.generation)
        or config.get("Image") != image
    ):
        raise RuntimeCheckError("runtime_identity")
    expected_image = host.inspect("image", image, deadline).get("Id")
    if (
        not isinstance(expected_image, str)
        or re.fullmatch(r"sha256:[0-9a-f]{64}", expected_image) is None
        or actual.get("Image") != expected_image
    ):
        raise RuntimeCheckError("runtime_image")
    if (
        type(settings.get("Memory")) is not int
        or settings["Memory"] != limit
        or type(settings.get("MemorySwap")) is not int
        or settings["MemorySwap"] != limit
        or str(reader_gid) not in {str(g) for g in settings.get("GroupAdd", [])}
    ):
        raise RuntimeCheckError("runtime_limits")
    mounts = actual.get("Mounts")
    if not isinstance(mounts, list):
        raise RuntimeCheckError("runtime_mounts")
    seen = set()
    for raw in mounts:
        mount = object_map(raw)
        target, source = mount.get("Destination"), mount.get("Source")
        if not isinstance(target, str) or not isinstance(source, str):
            raise RuntimeCheckError("runtime_mounts")
        if target in bindings:
            if (
                target in seen
                or mount.get("Type") != "bind"
                or mount.get("RW") is not False
                or source != str(bindings[target])
            ):
                raise RuntimeCheckError("runtime_mounts")
            seen.add(target)
        elif Path(target).is_relative_to("/run/secrets") or any(
            Path(source).is_relative_to(p) or Path(p).is_relative_to(source)
            for p in ("/run/sbam", "/proc", "/sys", "/dev", "/etc/sbam", "/var/run")
        ):
            raise RuntimeCheckError("runtime_mounts")
    if seen != set(bindings):
        raise RuntimeCheckError("runtime_mounts")
    before = host.stamp(pid)
    proc = Path(f"/proc/{pid}")
    rows = host.read(proc / "cgroup").splitlines()
    if len(rows) != 1 or not rows[0].startswith("0::/"):
        raise RuntimeCheckError("runtime_cgroup")
    group = Path(rows[0][3:])
    if ".." in group.parts or not any(
        p in {container, f"docker-{container}.scope"} for p in group.parts
    ):
        raise RuntimeCheckError("runtime_cgroup")
    controls = Path("/sys/fs/cgroup") / group.relative_to("/")
    if (
        host.read(controls / "memory.max").strip() != str(limit)
        or host.read(controls / "memory.swap.max").strip() != "0"
        or host.read(controls / "memory.swap.current").strip() != "0"
    ):
        raise RuntimeCheckError("runtime_kernel_limits")
    status = dict(
        row.split(":", 1) for row in host.read(proc / "status").splitlines() if ":" in row
    )
    uids, groups = [int(v) for v in status["Uid"].split()], [
        int(v) for v in status["Groups"].split()
    ]
    if len(uids) != 4 or any(uid <= 0 for uid in uids) or reader_gid not in groups:
        raise RuntimeCheckError("runtime_reader_identity")
    again = host.inspect("container", container, deadline)
    current_state = object_map(again.get("State"))
    stable_fields = ("Pid", "Running", "Restarting", "Dead", "Status", "Paused")
    if (
        any(current_state.get(k) != state.get(k) for k in stable_fields)
        or any(
            again.get(k) != actual.get(k) for k in ("Id", "Image", "HostConfig", "Mounts", "Config")
        )
        or host.read(proc / "cgroup").splitlines() != rows
        or host.stamp(pid) != before
    ):
        raise RuntimeCheckError("runtime_process_changed")
    end = clock()
    if type(end) not in (int, float) or not math.isfinite(end) or end < start or end >= deadline:
        raise RuntimeCheckError("runtime_deadline")
    return {
        "service": service,
        "container": container,
        "image_id": expected_image,
        "generation": str(plan.generation),
        "pid": pid,
        "memory_bytes": limit,
        "swap_max": 0,
    }
