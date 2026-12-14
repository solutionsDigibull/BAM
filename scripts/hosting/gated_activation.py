"""Create held consumers, attest before execution, then start in dependency order."""

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from activation_gate import ActivationGates
from activation_verifier import HeldProof, RunningVerifier, metadata_digest
from consumer_runtime import object_map
from docker_activation import ActivationError, DockerActivation


@dataclass(frozen=True)
class ServiceStart:
    kind: str
    command: tuple[str, ...] = field(repr=False)
    uid: int
    gid: int
    dependencies: Mapping[str, str]
    ingress: bool = False
    readiness: tuple[str, ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        if (
            self.kind not in {"job", "daemon"}
            or not isinstance(self.command, tuple)
            or not self.command
            or not isinstance(self.command[0], str)
            or not self.command[0].startswith("/")
            or len(self.command) > 256
            or any(not isinstance(a, str) or "\0" in a for a in self.command)
            or sum(len(a.encode()) + 1 for a in self.command) > 15000
            or type(self.uid) is not int
            or type(self.gid) is not int
            or not 0 < self.uid < 2**32 - 1
            or not 0 < self.gid < 2**32 - 1
            or not isinstance(self.readiness, tuple)
            or (
                self.kind == "daemon"
                and (
                    not self.readiness
                    or not isinstance(self.readiness[0], str)
                    or not self.readiness[0].startswith("/")
                )
            )
            or (self.kind == "job" and bool(self.readiness))
            or len(self.readiness) > 256
            or any(not isinstance(a, str) or "\0" in a for a in self.readiness)
            or sum(len(a.encode()) + 1 for a in self.readiness) > 15000
            or type(self.ingress) is not bool
            or (self.ingress and self.kind != "daemon")
            or any(
                v
                not in {
                    "service_started",
                    "service_healthy",
                    "service_completed_successfully",
                }
                for v in self.dependencies.values()
            )
        ):
            raise ActivationError("activation_start_policy")
        object.__setattr__(self, "dependencies", MappingProxyType(dict(self.dependencies)))


def startup_order(services: Mapping[str, ServiceStart]) -> tuple[str, ...]:
    if (
        not services
        or len(services) > 128
        or any(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", n) is None for n in services)
    ):
        raise ActivationError("activation_start_inventory")
    for name, service in services.items():
        if not set(service.dependencies) <= services.keys() or name in service.dependencies:
            raise ActivationError("activation_start_dependencies")
        for parent, condition in service.dependencies.items():
            if (
                (condition == "service_completed_successfully" and services[parent].kind != "job")
                or (condition == "service_healthy" and services[parent].kind != "daemon")
                or (services[parent].ingress and not service.ingress)
            ):
                raise ActivationError("activation_start_dependencies")
    ordered: list[str] = []
    while len(ordered) < len(services):
        ready = [
            name
            for name, service in services.items()
            if name not in ordered and set(service.dependencies) <= set(ordered)
        ]
        if not ready:
            raise ActivationError("activation_start_cycle")
        # Public entry points start only after every non-ingress service is verified.
        ready.sort(key=lambda name: (services[name].ingress, name))
        chosen = ready[0]
        if services[chosen].ingress and any(
            not s.ingress and n not in ordered for n, s in services.items()
        ):
            raise ActivationError("activation_start_dependencies")
        ordered.append(chosen)
    return tuple(ordered)


def render_gated_overlay(
    reader_overlay: bytes,
    services: Mapping[str, ServiceStart],
    gates: ActivationGates,
    generation: Path,
) -> bytes:
    """Private metadata, Compose !override prevents inherited command/capability merges."""
    startup_order(services)
    if (
        generation.parent != Path("/run/sbam")
        or re.fullmatch(r"v[1-9][0-9]*-[0-9a-f]{32}", generation.name) is None
    ):
        raise ActivationError("activation_start_inventory")
    base = object_map(json.loads(reader_overlay))
    protected = object_map(base.get("services"))
    if protected.keys() != services.keys() or gates.gates.keys() != services.keys():
        raise ActivationError("activation_start_inventory")
    lines = ["services:"]
    for name, spec in services.items():
        gate = gates.gates[name]
        if gate.uid != spec.uid or gate.gid != spec.gid:
            raise ActivationError("activation_gate_user")
        item = dict(object_map(protected[name]))
        item.update(
            restart="no",
            user=f"{spec.uid}:{spec.gid}",
            cap_add=[],
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            entrypoint=[
                "/bin/sh",
                "/sbam/activation-gate.sh",
                "/sbam/activation-control",
                gates.activation,
                *spec.command,
            ],
            command=[],
            healthcheck={"disable": True},
            labels={
                "org.sbam.activation": gates.activation,
                "org.sbam.generation": str(generation),
            },
            volumes=[
                {
                    "type": "bind",
                    "source": "/opt/sbam/hosting/activation-gate.sh",
                    "target": "/sbam/activation-gate.sh",
                    "read_only": True,
                    "bind": {"propagation": "rprivate", "create_host_path": False},
                },
                {
                    "type": "bind",
                    "source": str(gate.path),
                    "target": "/sbam/activation-control",
                    "read_only": False,
                    "bind": {"propagation": "rprivate", "create_host_path": False},
                },
            ],
        )
        lines.append(f"  {json.dumps(name)}:")
        for key, value in item.items():
            tag = (
                "!override "
                if key
                in {
                    "cap_add",
                    "cap_drop",
                    "security_opt",
                    "entrypoint",
                    "command",
                    "healthcheck",
                }
                else ""
            )
            lines.append(f"    {json.dumps(key)}: {tag}{json.dumps(value, separators=(',', ':'))}")
    lines.append("secrets: " + json.dumps(base.get("secrets", {}), separators=(",", ":")))
    result = ("\n".join(lines) + "\n").encode()
    if len(result) > 1024 * 1024:
        raise ActivationError("activation_overlay_limit")
    return result


@dataclass(frozen=True)
class CompletedJob:
    held: HeldProof
    exit_code: int = 0


class GatedActivation:
    """Internal gated lifecycle layered over the owned Docker actuator, no READY writes."""

    def __init__(
        self,
        actuator: DockerActivation,
        gates: ActivationGates,
        services: Mapping[str, ServiceStart],
        verifier: RunningVerifier,
        persist: Callable[[HeldProof | CompletedJob], None],
    ) -> None:
        if set(services) != set(actuator.plan.services) or gates.activation != actuator.activation:
            raise ActivationError("activation_start_inventory")
        self.order = startup_order(services)
        self.actuator, self.gates, self.services, self.verifier, self.persist = (
            actuator,
            gates,
            dict(services),
            verifier,
            persist,
        )
        self.proofs: dict[str, HeldProof] = {}
        self.completed: dict[str, CompletedJob] = {}
        actuator.stop_first = tuple(name for name, spec in services.items() if spec.ingress)

    def recreate(self, deadline: float) -> None:
        runtime = self.actuator
        if not runtime.quiesced or runtime.attempted:
            raise ActivationError("activation_not_quiesced")
        runtime.attempted = True
        runtime.creation_uncertain = True
        runtime.host.command(
            runtime.compose_arguments(
                ("create", "--no-build", "--pull", "never", "--force-recreate")
            ),
            deadline,
            environment={
                **runtime.release.images,
                "SBAM_SECRETS_DIR": str(runtime.plan.generation),
            },
        )
        runtime.capture_created(deadline)
        for service in self.order:
            container = runtime.created[service]
            before = runtime.host.inspect("container", container, deadline)
            runtime._identity(before, container, current=True)
            if object_map(before.get("State")).get("Running") is not False:
                raise ActivationError("activation_gate_already_running")
            runtime.creation_uncertain = True
            runtime.host.command(("container", "start", container), deadline)
            runtime.creation_uncertain = False
            while not self.gates.entered(service):
                if time.monotonic() >= deadline:
                    raise ActivationError("activation_gate_timeout")
                state = object_map(
                    runtime.host.inspect("container", container, deadline).get("State")
                )
                if state.get("Running") is not True:
                    raise ActivationError("activation_gate_not_running")
                time.sleep(min(0.01, max(0, deadline - time.monotonic())))

            def pre_execution(service: str = service, container: str = container) -> None:
                runtime.creation_uncertain = True
                proof = self.verifier.verify_held(service, container, deadline)
                runtime.creation_uncertain = False
                spec = self.services[service]
                if proof.uid != spec.uid or proof.gid != spec.gid:
                    raise ActivationError("activation_gate_user")
                self.persist(proof)
                self.proofs[service] = proof

            self.gates.release(service, pre_execution, deadline)
            if self.services[service].kind == "job":
                while time.monotonic() < deadline:
                    actual = runtime.host.inspect("container", container, deadline)
                    runtime._identity(actual, container, current=True)
                    state = object_map(actual.get("State"))
                    if state.get("Running") is False:
                        self._job_terminal(service, actual)
                        job = CompletedJob(self.proofs[service])
                        self.persist(job)
                        self.completed[service] = job
                        break
                    time.sleep(min(0.05, max(0, deadline - time.monotonic())))
                else:
                    raise ActivationError("activation_job_timeout")
            else:
                self._daemon(service, container, deadline)

    def _daemon(self, service: str, container: str, deadline: float) -> None:
        expected = self.proofs[service]
        self.actuator.creation_uncertain = True
        if self.verifier.verify_released(service, container, deadline) != expected:
            raise ActivationError("activation_process_replaced")
        spec = self.services[service]
        # A cancelled Docker exec can outlive its client. Retain uncertainty until ACK.
        self.actuator.creation_uncertain = True
        self.actuator.host.command(
            (
                "exec",
                "--user",
                f"{spec.uid}:{spec.gid}",
                "--workdir",
                "/",
                container,
                *spec.readiness,
            ),
            deadline,
        )
        if self.verifier.verify_released(service, container, deadline) != expected:
            raise ActivationError("activation_process_replaced")
        self.actuator.creation_uncertain = False

    def _job_terminal(self, service: str, actual: dict[str, object]) -> None:
        state = object_map(actual.get("State"))
        if (
            state.get("Running") is not False
            or state.get("Status") != "exited"
            or type(state.get("ExitCode")) is not int
            or state.get("ExitCode") != 0
            or state.get("OOMKilled") is not False
            or state.get("Paused") is not False
            or type(state.get("Pid")) is not int
            or state.get("Pid") != 0
            or state.get("Restarting") is not False
            or state.get("Dead") is not False
            or state.get("StartedAt", "") != self.proofs[service].container_started_at
            or metadata_digest(actual) != self.proofs[service].metadata_sha256
        ):
            raise ActivationError("activation_job_unverified")

    def verify(self, deadline: float) -> None:
        runtime = self.actuator
        inventory = runtime.host.inventory(runtime.project, deadline)
        if (
            runtime.creation_uncertain
            or set(inventory) != set(runtime.created.values())
            or set(self.proofs) != set(self.services)
        ):
            raise ActivationError("activation_incomplete_inventory")
        for service, container in runtime.created.items():
            runtime._identity(inventory[container], container, current=True)
            if self.services[service].kind == "job":
                if service not in self.completed:
                    raise ActivationError("activation_job_unverified")
                self._job_terminal(service, inventory[container])
            else:
                self._daemon(service, container, deadline)
        again = runtime.host.inventory(runtime.project, deadline)
        if set(again) != set(inventory):
            raise ActivationError("activation_inventory_changed")
        for container in inventory:
            if again[container] != inventory[container]:
                raise ActivationError("activation_inventory_changed")
