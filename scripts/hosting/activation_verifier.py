"""Concrete running-consumer verifier; completed jobs require separate captured evidence."""

import hashlib
import json
import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from boot_policy import ConsumerPlan
from consumer_runtime import check_reader, object_map
from docker_activation import ActivationError, LocalDocker
from runtime_isolation import IsolationPlan, verify_isolation


def metadata_digest(actual: Mapping[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(
            {key: actual.get(key) for key in ("Id", "Image", "Config", "HostConfig", "Mounts")},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


@dataclass(frozen=True)
class HeldProof:
    service: str
    container: str
    image_id: str
    pid: int
    start_stamp: str
    metadata_sha256: str
    uid: int
    gid: int
    container_started_at: str = ""


class RunningVerifier:
    """Combines trusted mount inventory, kernel checks and open-only permission probes.

    Neither expected isolation nor bindings may be derived from observed containers.
    This verifier refuses completed one-shot jobs, even with exit0: accepting those
    requires a separately captured pre-execution/cgroup/file-access proof.
    """

    def __init__(
        self,
        host: LocalDocker,
        plan: ConsumerPlan,
        *,
        project: str,
        activation: str,
        isolation: Mapping[str, IsolationPlan],
        bindings: Mapping[str, Mapping[str, Path]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if set(isolation) != set(plan.services) or set(bindings) != set(plan.readers):
            raise ActivationError("activation_verifier_inventory")
        self.host, self.plan, self.project, self.activation = (
            host,
            plan,
            project,
            activation,
        )
        self.isolation = dict(isolation)
        self.bindings = {service: dict(mounts) for service, mounts in bindings.items()}
        self.clock, self.last = clock, float("-inf")

    def _time(self, deadline: float) -> float:
        now = self.clock()
        if (
            not math.isfinite(now)
            or not math.isfinite(deadline)
            or now < self.last
            or now >= deadline
        ):
            raise ActivationError("activation_verifier_deadline")
        self.last = now
        return now

    def __call__(self, service: str, container: str, deadline: float) -> None:
        self._verify(service, container, deadline, held=False)

    def verify_released(self, service: str, container: str, deadline: float) -> HeldProof:
        """Security proof only; caller must run the separately approved readiness command."""
        return self._verify(service, container, deadline, held=False, controlled=True)

    def verify_held(self, service: str, container: str, deadline: float) -> HeldProof:
        """Prove the controlled shell is waiting before any application/job command."""
        return self._verify(service, container, deadline, held=True)

    def _verify(
        self,
        service: str,
        container: str,
        deadline: float,
        *,
        held: bool,
        controlled: bool = False,
    ) -> HeldProof:
        self._time(deadline)
        if service not in self.isolation or re.fullmatch(r"[0-9a-f]{64}", container) is None:
            raise ActivationError("activation_verifier_inventory")
        while True:
            actual = self.host.inspect("container", container, deadline)
            state = object_map(actual.get("State"))
            if (
                state.get("Running") is not True
                or state.get("Restarting") is not False
                or state.get("Dead") is not False
                or state.get("Paused") is not False
                or state.get("Status") != "running"
            ):
                raise ActivationError("activation_not_running_or_job_unverified")
            if held or controlled or state.get("Health") == "healthy":
                break
            if state.get("Health") != "starting":
                raise ActivationError("activation_unhealthy")
            remaining = deadline - self._time(deadline)
            time.sleep(min(0.05, remaining))
        verify_isolation(self.isolation[service], actual)
        restart = object_map(object_map(actual.get("HostConfig")).get("RestartPolicy"))
        if restart.get("Name") != "no" or restart.get("MaximumRetryCount") != 0:
            raise ActivationError("activation_runtime_restart_policy")
        config = object_map(actual.get("Config"))
        if (held or controlled) and (
            object_map(config.get("Healthcheck")).get("Test") != ["NONE"]
            or state.get("Health") is not None
        ):
            raise ActivationError("activation_ungated_healthcheck")
        labels = object_map(config.get("Labels"))
        image_id = self.host.inspect("image", self.plan.images[service], deadline).get("Id")
        if (
            actual.get("Id") != container
            or config.get("Image") != self.plan.images[service]
            or labels.get("com.docker.compose.project") != self.project
            or labels.get("com.docker.compose.service") != service
            or labels.get("com.docker.compose.oneoff") not in {"false", "False"}
            or labels.get("org.sbam.activation") != self.activation
            or labels.get("org.sbam.generation") != str(self.plan.generation)
            or not isinstance(image_id, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) is None
            or actual.get("Image") != image_id
        ):
            raise ActivationError("activation_verifier_identity")
        pid = state.get("Pid")
        if type(pid) is not int or pid <= 1:
            raise ActivationError("activation_verifier_process")
        stamp = self.host.stamp(pid)
        started = state.get("StartedAt", "")
        if (held or controlled) and (
            not isinstance(started, str)
            or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z", started) is None
        ):
            raise ActivationError("activation_start_identity")
        if held:
            mounts = {mount.target: mount for mount in self.isolation[service].mounts}
            script, control = mounts.get("/sbam/activation-gate.sh"), mounts.get(
                "/sbam/activation-control"
            )
            if (
                script is None
                or script.kind != "bind"
                or not script.readonly
                or script.source != "/opt/sbam/hosting/activation-gate.sh"
                or control is None
                or control.kind != "bind"
                or control.readonly
                or control.source != str(Path("/run/sbam-gates") / self.activation / service)
                or not self.host.read(Path(f"/proc/{pid}/cmdline")).startswith(
                    f"/bin/sh\0/sbam/activation-gate.sh\0/sbam/activation-control\0{self.activation}\0"
                )
            ):
                raise ActivationError("activation_gate_process")
        status = dict(
            line.split(":", 1)
            for line in self.host.read(Path(f"/proc/{pid}/status")).splitlines()
            if ":" in line
        )
        try:
            uids = [int(value) for value in status["Uid"].split()]
            gids = [int(value) for value in status["Gid"].split()]
            if len(uids) != 4 or len(gids) != 4 or any(value < 0 for value in (*uids, *gids)):
                raise ActivationError("activation_process_privilege")
            if held and (min(*uids, *gids) <= 0 or len(set(uids)) != 1 or len(set(gids)) != 1):
                raise ActivationError("activation_gate_user")
            if (
                status["NoNewPrivs"].strip() != "1"
                or any(
                    int(status[name].strip(), 16) != 0
                    for name in ("CapEff", "CapPrm", "CapAmb", "CapBnd")
                )
                or status["Seccomp"].strip() != "2"
            ):
                raise ActivationError("activation_process_privilege")
        except (KeyError, ValueError):
            raise ActivationError("activation_process_privilege") from None
        for mount in actual.get("Mounts", []):
            entry = object_map(mount)
            if entry.get("Type") == "volume":
                name = entry.get("Name")
                if not isinstance(name, str):
                    raise ActivationError("activation_volume_provenance")
                raw = self.host.command(
                    (
                        "volume",
                        "inspect",
                        "--format",
                        '{"Name":{{json .Name}},"Driver":{{json .Driver}},'
                        '"Scope":{{json .Scope}},"Options":{{json .Options}},'
                        '"Mountpoint":{{json .Mountpoint}},'
                        '"Project":{{json (index .Labels "com.docker.compose.project")}}}',
                        name,
                    ),
                    deadline,
                )
                try:
                    volume = object_map(json.loads(raw))
                except (ValueError, TypeError):
                    raise ActivationError("activation_volume_provenance") from None
                if (
                    volume.get("Name") != name
                    or volume.get("Driver") != "local"
                    or volume.get("Scope") != "local"
                    or volume.get("Options") not in (None, {})
                    or volume.get("Project") != self.project
                    or volume.get("Mountpoint") != entry.get("Source")
                ):
                    raise ActivationError("activation_volume_provenance")
        if service in self.plan.readers:
            bindings = self.bindings[service]
            check_reader(
                self.plan,
                service,
                self.project,
                self.activation,
                container,
                bindings,
                deadline,
                host=self.host,
                clock=self.clock,
            )
            try:
                uid, gid = int(status["Uid"].split()[0]), int(status["Gid"].split()[0])
            except (KeyError, ValueError, IndexError):
                raise ActivationError("activation_file_probe_identity") from None
            if uid <= 0 or gid < 0:
                raise ActivationError("activation_file_probe_identity")
            for target, source in bindings.items():
                # Open a descriptor without reading or printing any secret bytes.
                self.host.command(
                    (
                        "exec",
                        "--user",
                        f"{uid}:{gid}",
                        "--workdir",
                        "/",
                        container,
                        "/bin/sh",
                        "-c",
                        'test "$(id -u)" = "$1" && exec 3<"$2"',
                        "sbam-open-check",
                        str(uid),
                        target,
                    ),
                    deadline,
                )
                self.host.runner(
                    (
                        "/usr/bin/setpriv",
                        "--reuid=65534",
                        "--regid=65534",
                        "--clear-groups",
                        "--no-new-privs",
                        "/bin/sh",
                        "-c",
                        'if (exec 3<"$1") 2>/dev/null; then exit 1; else exit 0; fi',
                        "sbam-denial-check",
                        str(source),
                    ),
                    cwd=self.host.cwd,
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                    deadline=deadline,
                    cleanup_deadline=self.host.cleanup_deadline,
                    output_limit=4096,
                )
        elif any(
            str(mount.source).startswith("/run/sbam/") or mount.target.startswith("/run/secrets/")
            for mount in self.isolation[service].mounts
        ):
            raise ActivationError("activation_nonreader_secret_mount")
        again = self.host.inspect("container", container, deadline)
        before_state, after_state = object_map(actual.get("State")), object_map(again.get("State"))
        if (
            metadata_digest(again) != metadata_digest(actual)
            or self.host.stamp(pid) != stamp
            or any(
                before_state.get(k) != after_state.get(k)
                for k in (
                    "Pid",
                    "Running",
                    "Restarting",
                    "Dead",
                    "Paused",
                    "Status",
                    "ExitCode",
                )
            )
            or (not held and not controlled and after_state.get("Health") != "healthy")
        ):
            raise ActivationError("activation_verifier_changed")
        final = dict(
            line.split(":", 1)
            for line in self.host.read(Path(f"/proc/{pid}/status")).splitlines()
            if ":" in line
        )
        if any(
            final.get(k) != status.get(k)
            for k in (
                "Uid",
                "Gid",
                "Groups",
                "NoNewPrivs",
                "CapEff",
                "CapPrm",
                "CapAmb",
                "CapBnd",
                "Seccomp",
            )
        ):
            raise ActivationError("activation_verifier_changed")
        self._time(deadline)
        return HeldProof(
            service,
            container,
            image_id,
            pid,
            stamp,
            metadata_digest(actual),
            uids[0],
            gids[0],
            started,
        )
