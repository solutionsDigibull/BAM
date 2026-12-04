"""Concrete owned Docker recreation/reconciliation; never infers readiness from CLI exit."""

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from boot_policy import ConsumerPlan, ReleasePlan
from consumer_runtime import LABELS, DockerHost, object_map
from owned_command import CommandResult, run_command

HOST_FIELDS = (
    "RestartPolicy",
    "Privileged",
    "CapDrop",
    "CapAdd",
    "Devices",
    "DeviceRequests",
    "DeviceCgroupRules",
    "VolumesFrom",
    "SecurityOpt",
    "ReadonlyRootfs",
    "PidMode",
    "UTSMode",
    "UsernsMode",
    "IpcMode",
    "CgroupnsMode",
    "NetworkMode",
    "Memory",
    "MemorySwap",
    "GroupAdd",
)
INSPECT = (
    '{"Id":{{json .Id}},"Image":{{json .Image}},"Config":{"Image":{{json .Config.Image}},'
    '"Healthcheck":{{if .Config.Healthcheck}}{"Test":'
    "{{if eq (len .Config.Healthcheck.Test) 1}}"
    '{{if eq (index .Config.Healthcheck.Test 0) "NONE"}}["NONE"]{{else}}[]{{end}}'
    '{{else}}[]{{end}}}{{else}}null{{end}},"Labels":{'
    + ",".join(
        json.dumps(label) + ":{{json (index .Config.Labels " + json.dumps(label) + ")}}"
        for label in LABELS
    )
    + '}},"HostConfig":{'
    + ",".join(json.dumps(key) + ":{{json .HostConfig." + key + "}}" for key in HOST_FIELDS)
    + '},"Mounts":{{json .Mounts}},"State":{"Pid":{{json .State.Pid}},'
    '"Running":{{json .State.Running}},"Restarting":{{json .State.Restarting}},'
    '"Paused":{{json .State.Paused}},"Dead":{{json .State.Dead}},'
    '"StartedAt":{{json .State.StartedAt}},"Status":{{json .State.Status}},'
    '"ExitCode":{{json .State.ExitCode}},"OOMKilled":{{json .State.OOMKilled}},'
    '"Health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}}}}'
)


class ActivationError(Exception):
    """Fixed diagnostics only. Failure/uncertainty must withhold readiness."""


class LocalDocker(DockerHost):
    """Bounded redacted transport, reusing proc/cgroup readers from the reader gate."""

    def __init__(
        self,
        cwd: Path,
        config: Path,
        cleanup_deadline: float,
        runner: Callable[..., CommandResult] = run_command,
    ) -> None:
        self.cwd, self.config, self.cleanup_deadline, self.runner = (
            cwd,
            config,
            cleanup_deadline,
            runner,
        )

    def command(
        self,
        args: tuple[str, ...],
        deadline: float,
        *,
        environment: Mapping[str, str] | None = None,
    ) -> bytes:
        extra = dict(environment or {})
        if any(
            key != "SBAM_SECRETS_DIR" and re.fullmatch(r"SBAM_[A-Z_]+_IMAGE", key) is None
            for key in extra
        ):
            raise ActivationError("activation_invalid_environment")
        return self.runner(
            (
                "/usr/bin/docker",
                "--host=unix:///var/run/docker.sock",
                "--config=" + str(self.config),
                *args,
            ),
            cwd=self.cwd,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", **extra},
            deadline=deadline,
            cleanup_deadline=self.cleanup_deadline,
            output_limit=1024 * 1024,
        ).stdout

    def inspect(self, kind: str, target: str, deadline: float) -> dict[str, Any]:
        if (
            kind not in {"container", "image"}
            or (kind == "container" and re.fullmatch(r"[0-9a-f]{64}", target) is None)
            or (
                kind == "image"
                and re.fullmatch(r"[a-z0-9./_:-]+@sha256:[0-9a-f]{64}", target) is None
            )
        ):
            raise ActivationError("activation_invalid_inspect")
        result = self.command(
            (
                kind,
                "inspect",
                "--format",
                INSPECT if kind == "container" else '{"Id":{{json .Id}}}',
                target,
            ),
            deadline,
        )
        try:
            return object_map(json.loads(result))
        except (ValueError, TypeError):
            raise ActivationError("activation_invalid_inspect") from None

    def inventory(self, project: str, deadline: float) -> dict[str, dict[str, Any]]:
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project) is None:
            raise ActivationError("activation_invalid_project")
        raw = self.command(
            (
                "container",
                "ls",
                "--all",
                "--no-trunc",
                "--filter",
                "label=com.docker.compose.project=" + project,
                "--format",
                "{{.ID}}",
            ),
            deadline,
        )
        try:
            ids = raw.decode("ascii").splitlines()
        except UnicodeError:
            raise ActivationError("activation_inventory") from None
        if (
            len(ids) > 128
            or len(set(ids)) != len(ids)
            or any(re.fullmatch(r"[0-9a-f]{64}", value) is None for value in ids)
        ):
            raise ActivationError("activation_inventory")
        return {value: self.inspect("container", value, deadline) for value in ids}


class DockerActivation:
    """Internal actuator; caller holds activation lock and supplies verified immutable inputs.

    This class never writes READY. `verify` must prove the whole exact inventory through
    a concrete verifier before the outer controller may publish its protected receipt.
    """

    def __init__(
        self,
        host: LocalDocker,
        release: ReleasePlan,
        plan: ConsumerPlan,
        *,
        project: str,
        activation: str,
        release_dir: Path,
        overlay: Path,
        previous: Mapping[str, str],
        verifier: Callable[[str, str, float], None],
    ) -> None:
        if (
            re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project) is None
            or re.fullmatch(r"[0-9a-f]{32}", activation) is None
            or not release_dir.is_absolute()
            or ".." in release_dir.parts
            or str(release_dir).startswith("//")
            or host.cwd != release_dir
            or plan.generation.parent != Path("/run/sbam")
            or re.fullmatch(r"v[1-9][0-9]*-[0-9a-f]{32}", plan.generation.name) is None
            or overlay.parent != plan.generation
            or overlay.name != f"activation-{activation}.json"
            or len(set(plan.services)) != len(plan.services)
            or not plan.services
            or any(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", s) is None for s in plan.services)
            or any(not f.startswith("compose/") or ".." in Path(f).parts for f in release.files)
            or not release.files
            or any(re.fullmatch(r"[a-z][a-z0-9-]*", p) is None for p in release.profiles)
            or any(
                re.fullmatch(r"SBAM_[A-Z_]+_IMAGE", k) is None
                or re.fullmatch(r"[a-z0-9./_:-]+@sha256:[0-9a-f]{64}", v) is None
                for k, v in release.images.items()
            )
            or any(service not in plan.services for service in previous)
            or len(set(previous.values())) != len(previous)
            or any(re.fullmatch(r"[0-9a-f]{64}", value) is None for value in previous.values())
        ):
            raise ActivationError("activation_invalid_input")
        self.host, self.release, self.plan = host, release, plan
        self.project, self.activation, self.release_dir, self.overlay = (
            project,
            activation,
            release_dir,
            overlay,
        )
        self.previous, self.verifier = dict(previous), verifier
        self.created: dict[str, str] = {}
        self.creation_uncertain = False
        self.quiesced = False
        self.attempted = False
        self.stop_first: tuple[str, ...] = ()

    def _identity(self, record: dict[str, Any], container: str, *, current: bool) -> str:
        labels = object_map(object_map(record.get("Config")).get("Labels"))
        service = labels.get("com.docker.compose.service")
        if (
            record.get("Id") != container
            or service not in self.plan.services
            or labels.get("com.docker.compose.project") != self.project
            or labels.get("com.docker.compose.oneoff") not in {"false", "False"}
            or (
                current
                and (
                    labels.get("org.sbam.activation") != self.activation
                    or labels.get("org.sbam.generation") != str(self.plan.generation)
                )
            )
        ):
            raise ActivationError("activation_container_identity")
        return str(service)

    def quiesce(self, deadline: float) -> None:
        inventory = self.host.inventory(self.project, deadline)
        if set(inventory) != set(self.previous.values()):
            raise ActivationError("activation_unowned_previous_inventory")
        for container, record in inventory.items():
            service = self._identity(record, container, current=False)
            if self.previous.get(service) != container:
                raise ActivationError("activation_previous_identity")
        # Reinspect immediately before mutation; never stop by name, project wildcard,
        # image, host process scan or current observation alone.
        for container, record in inventory.items():
            if self.host.inspect("container", container, deadline) != record:
                raise ActivationError("activation_previous_changed")
        first = {self.previous[service] for service in self.stop_first if service in self.previous}
        for batch in (first, set(inventory) - first):
            if batch:
                self.host.command(("container", "stop", *sorted(batch)), deadline)
                for container in batch:
                    state = object_map(
                        self.host.inspect("container", container, deadline).get("State")
                    )
                    if state.get("Running") is not False or state.get("Restarting") is not False:
                        raise ActivationError("activation_previous_not_stopped")
        for container in inventory:
            state = object_map(self.host.inspect("container", container, deadline).get("State"))
            if state.get("Running") is not False or state.get("Restarting") is not False:
                raise ActivationError("activation_previous_not_stopped")
        self.quiesced = True

    def compose_arguments(self, operation: tuple[str, ...]) -> tuple[str, ...]:
        args = [
            "compose",
            "--ansi",
            "never",
            "--project-directory",
            str(self.release_dir),
            "--project-name",
            self.project,
            "--env-file",
            str(self.plan.generation / ".compose.env"),
        ]
        for profile in self.release.profiles:
            args.extend(("--profile", profile))
        for file in self.release.files:
            args.extend(("--file", str(self.release_dir / file)))
        args.extend(("--file", str(self.overlay), *operation, *self.plan.services))
        return tuple(args)

    def recreate(self, deadline: float) -> None:
        if not self.quiesced or self.attempted:
            raise ActivationError("activation_not_quiesced")
        self.attempted = True
        self.creation_uncertain = True
        self.host.command(
            self.compose_arguments(
                ("up", "--detach", "--no-build", "--pull", "never", "--force-recreate")
            ),
            deadline,
            environment={
                **self.release.images,
                "SBAM_SECRETS_DIR": str(self.plan.generation),
            },
        )
        self.capture_created(deadline)

    def capture_created(self, deadline: float) -> None:
        inventory = self.host.inventory(self.project, deadline)
        created: dict[str, str] = {}
        for container, record in inventory.items():
            service = self._identity(record, container, current=True)
            if service in created:
                raise ActivationError("activation_duplicate_service")
            if object_map(record.get("Config")).get("Image") != self.plan.images[service]:
                raise ActivationError("activation_image_changed")
            created[service] = container
        if set(created) != set(self.plan.services):
            raise ActivationError("activation_incomplete_inventory")
        self.created = created
        self.creation_uncertain = False

    def verify(self, deadline: float) -> None:
        if self.creation_uncertain or set(self.created) != set(self.plan.services):
            raise ActivationError("activation_incomplete_inventory")
        before = self.host.inventory(self.project, deadline)
        if set(before) != set(self.created.values()):
            raise ActivationError("activation_inventory_changed")
        for service, container in self.created.items():
            self._identity(before[container], container, current=True)
            self.verifier(service, container, deadline)
        after = self.host.inventory(self.project, deadline)
        if set(after) != set(before):
            raise ActivationError("activation_inventory_changed")
        for container, record in after.items():
            self._identity(record, container, current=True)
            previous = before[container]
            state, earlier = object_map(record.get("State")), object_map(previous.get("State"))
            if (
                any(
                    record.get(k) != previous.get(k)
                    for k in ("Id", "Image", "Config", "HostConfig", "Mounts")
                )
                or any(
                    state.get(k) != earlier.get(k)
                    for k in (
                        "Pid",
                        "Running",
                        "Restarting",
                        "Paused",
                        "Dead",
                        "Status",
                        "ExitCode",
                    )
                )
                or (state.get("Running") is True and state.get("Health") != "healthy")
            ):
                raise ActivationError("activation_inventory_changed")

    def stop_owned(self, deadline: float) -> None:
        inventory = self.host.inventory(self.project, deadline)
        owned = []
        for container, record in inventory.items():
            labels = object_map(object_map(record.get("Config")).get("Labels"))
            if labels.get("org.sbam.activation") == self.activation:
                self._identity(record, container, current=True)
                owned.append(container)
        for container in owned:
            self._identity(
                self.host.inspect("container", container, deadline),
                container,
                current=True,
            )
        if owned:
            self.host.command(("container", "stop", *sorted(owned)), deadline)
        for record in self.host.inventory(self.project, deadline).values():
            labels = object_map(object_map(record.get("Config")).get("Labels"))
            if labels.get("org.sbam.activation") == self.activation:
                state = object_map(record.get("State"))
                if state.get("Running") is not False or state.get("Restarting") is not False:
                    raise ActivationError("activation_cleanup_incomplete")
            elif (
                record.get("Id") not in self.previous.values()
                or object_map(record.get("State")).get("Running") is not False
            ):
                raise ActivationError("activation_foreign_or_live_previous")
        if self.creation_uncertain:
            # A killed Compose client does not cancel a pending daemon create/start.
            # Even an empty scan cannot establish that a late container will not appear.
            raise ActivationError("activation_daemon_uncertain")
