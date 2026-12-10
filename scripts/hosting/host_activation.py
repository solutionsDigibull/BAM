#!/usr/bin/env python3
"""Host-only startup/rotation orchestration. Never installs, enables or unseals a service."""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import resource
import stat
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

# Isolated Python (-I) deliberately omits the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from activation_gate import ActivationGates
from activation_verifier import RunningVerifier
from boot_controller import Activation, Outcome, Publication, activate
from boot_policy import ConsumerPlan, ReleasePlan, release_plan
from compose_planner import plan_compose
from docker_activation import (
    ActivationError,
    DockerActivation,
    LocalDocker,
)
from gated_activation import (
    CompletedJob,
    GatedActivation,
    ServiceStart,
    render_gated_overlay,
)
from openbao_host import trusted
from openbao_runtime import (
    Bundle,
    Credentials,
    Vault,
    deliver,
    unique_object,
)
from owned_command import CommandError, CommandResult, run_command
from runtime_isolation import ApprovedMount, IsolationPlan

ROOT = Path("/run/sbam")
GATES = Path("/run/sbam-gates")
STATE = Path("/var/lib/sbam-hosting")
PACKAGE = Path("/opt/sbam/hosting")
CONFIG = Path("/etc/sbam/activation.json")
CONTROL = Path("/sys/fs/cgroup/system.slice/sbam-stack.service")


def unit_members() -> set[int]:
    """Observe the dedicated unit only; never search or signal unrelated host processes."""
    group = CONTROL
    if any(item.is_dir() for item in group.iterdir()):
        raise ActivationError("activation_controller_children_uncertain")
    with (group / "cgroup.procs").open() as stream:
        value = stream.read(16385)
    if len(value) > 16384:
        raise ActivationError("activation_controller_children_uncertain")
    raw = value.splitlines()
    if any(re.fullmatch(r"[1-9][0-9]*", value) is None for value in raw):
        raise ActivationError("activation_controller_children_uncertain")
    members = {int(value) for value in raw}
    if len(members) != len(raw):
        raise ActivationError("activation_controller_children_uncertain")
    return members


class UnitCommands:
    """Supplement owned-group cleanup with dedicated-unit closure observation.

    Does not attest universal descendant containment or cancel Docker daemon work.
    The source unit's nondelegated, read-only cgroup and capability restrictions still
    require actual loaded-unit acceptance. Never signal an unknown PID from a census.
    """

    def __init__(self) -> None:
        self.uncertain = False

    def _check(self) -> None:
        try:
            if unit_members() != {os.getpid()}:
                raise ActivationError("activation_controller_children_uncertain")
        except Exception:
            self.uncertain = True
            raise ActivationError("activation_controller_children_uncertain") from None

    def __call__(self, argv: tuple[str, ...], **kwargs: Any) -> CommandResult:
        self._check()
        try:
            result = run_command(argv, **kwargs)
        except BaseException as error:
            if isinstance(error, CommandError) and (
                not error.cleanup_complete or not error.resources_closed
            ):
                self.uncertain = True
            try:
                self._check()
            except Exception:
                self.uncertain = True
            raise
        self._check()
        return result


def publisher() -> Any:
    source = Path(__file__).with_name("sbam-sync-secrets.py")
    spec = importlib.util.spec_from_file_location("sbam_host_publication", source)
    if spec is None or spec.loader is None:
        raise ActivationError("activation_publication_module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_json(path: Path, limit: int = 1024 * 1024) -> dict[str, Any]:
    value = json.loads(trusted(path, limit)[0], object_pairs_hook=unique_object)
    if not isinstance(value, dict):
        raise ActivationError("activation_invalid_metadata")
    return value


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    """Protected metadata only; callers never pass bundle values or resolved environments."""
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex)
    fd: int | None = None
    parent: int | None = None
    primary: BaseException | None = None
    cleanup_failed = False
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
        with os.fdopen(fd, "w", closefd=False) as stream:
            json.dump(value, stream, sort_keys=True, separators=(",", ":"))
            stream.flush()
            os.fsync(fd)
        os.replace(temporary, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        os.fsync(parent)
    except BaseException as error:  # preserve interruption; redact metadata IO
        primary = error
    for descriptor in (parent, fd):
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                cleanup_failed = True
    try:
        temporary.unlink(missing_ok=True)
    except OSError:
        cleanup_failed = True
    if isinstance(primary, (KeyboardInterrupt, SystemExit)):
        raise primary
    if primary is not None:
        raise ActivationError("activation_metadata_write_uncertain") from None
    if cleanup_failed:
        raise ActivationError("activation_metadata_cleanup_uncertain")


def policy(path: Path) -> tuple[dict[str, Any], str]:
    raw = trusted(path, 1024 * 1024)[0]
    data = json.loads(raw, object_pairs_hook=unique_object)
    required = {
        "schema_version",
        "release",
        "environment",
        "profiles",
        "available_profiles",
        "project",
        "files",
        "service_images",
        "starts",
        "isolation",
        "bindings",
        "secret_names",
        "setting_names",
    }
    if (
        not isinstance(data, dict)
        or set(data) != required
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
    ):
        raise ActivationError("activation_invalid_policy")
    patterns = {
        "release": r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}",
        "project": r"[a-z0-9][a-z0-9_-]{0,62}",
    }
    if any(
        not isinstance(data[key], str) or re.fullmatch(pattern, data[key]) is None
        for key, pattern in patterns.items()
    ) or data["environment"] not in ("dev", "staging", "prod"):
        raise ActivationError("activation_invalid_policy")
    for key in ("profiles", "available_profiles", "secret_names", "setting_names"):
        items = data[key]
        if (
            not isinstance(items, list)
            or (key in {"secret_names", "setting_names"} and not items)
            or any(not isinstance(v, str) for v in items)
            or len(items) != len(set(items))
        ):
            raise ActivationError("activation_invalid_policy")
    for key in ("files", "service_images", "starts", "isolation", "bindings"):
        if not isinstance(data[key], dict) or (key != "bindings" and not data[key]):
            raise ActivationError("activation_invalid_policy")
    for name, digest in data["files"].items():
        relative = Path(name)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or str(relative) != name
            or not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        ):
            raise ActivationError("activation_release_manifest")
    if any(re.fullmatch(r"[a-z][a-z0-9_]*", n) is None for n in data["secret_names"]) or any(
        re.fullmatch(r"[A-Z][A-Z0-9_]*", n) is None for n in data["setting_names"]
    ):
        raise ActivationError("activation_invalid_policy")
    return data, hashlib.sha256(raw).hexdigest()


def validate_model(
    model: dict[str, Any],
    services: dict[str, ServiceStart],
    isolation: dict[str, IsolationPlan],
    generation: Path,
    activation: str,
) -> None:
    """Before any Docker create: reject alternate execution, privilege and mount channels."""
    selected = model.get("services")
    if (
        not isinstance(selected, dict)
        or set(selected) != set(services)
        or set(isolation) != set(services)
    ):
        raise ActivationError("activation_model_inventory")
    for name, spec in services.items():
        raw = selected[name]
        if not isinstance(raw, dict):
            raise ActivationError("activation_model_inventory")
        if (
            raw.get("user") != f"{spec.uid}:{spec.gid}"
            or raw.get("restart") != "no"
            or raw.get("entrypoint")
            != [
                "/bin/sh",
                "/sbam/activation-gate.sh",
                "/sbam/activation-control",
                activation,
                *spec.command,
            ]
            or raw.get("command") not in (None, [])
            or raw.get("healthcheck") != {"disable": True}
            or raw.get("cap_add", []) not in (None, [])
            or raw.get("cap_drop") != ["ALL"]
            or raw.get("security_opt") != ["no-new-privileges:true"]
            or raw.get("privileged", False) is not False
            or raw.get("use_api_socket", False) is not False
            or raw.get("read_only", False) is not isolation[name].readonly_root
            or any(
                raw.get(key) not in (None, [], {})
                for key in (
                    "configs",
                    "devices",
                    "device_cgroup_rules",
                    "volumes_from",
                    "post_start",
                    "pre_start",
                    "pre_stop",
                    "gpus",
                    "provider",
                    "credential_spec",
                    "develop",
                )
            )
            or any(
                raw.get(key) not in (None, "")
                for key in ("pid", "ipc", "uts", "userns_mode", "cgroup")
            )
            or raw.get("network_mode") is not None
        ):
            raise ActivationError("activation_model_privilege")
        dependencies = raw.get("depends_on", {})
        if not isinstance(dependencies, dict) or {
            parent: item.get("condition") for parent, item in dependencies.items()
        } != dict(spec.dependencies):
            raise ActivationError("activation_model_dependencies")
        networks = raw.get("networks")
        definitions = model.get("networks", {})
        if (
            not isinstance(networks, dict)
            or len(networks) != 1
            or any(
                definitions.get(n, {}).get("name") != isolation[name].network_mode for n in networks
            )
        ):
            raise ActivationError("activation_model_network")
        mounts: list[ApprovedMount] = []
        for item in raw.get("volumes", []):
            kind, source = item.get("type"), item.get("source", "")
            if kind == "volume":
                definition = model.get("volumes", {}).get(source, {})
                if (
                    definition.get("driver", "local") != "local"
                    or definition.get("driver_opts")
                    or definition.get("external")
                ):
                    raise ActivationError("activation_model_mount")
                source = definition.get("name")
            mounts.append(
                ApprovedMount(
                    kind,
                    source,
                    item["target"],
                    item.get("read_only", False),
                    "rprivate" if kind == "bind" else "",
                )
            )
            if kind == "bind" and item.get("bind", {}).get("propagation", "rprivate") != "rprivate":
                raise ActivationError("activation_model_mount")
        for item in raw.get("secrets", []):
            source = model.get("secrets", {}).get(item["source"], {}).get("file")
            target = item.get("target", item["source"])
            if not target.startswith("/"):
                target = "/run/secrets/" + target
            mounts.append(ApprovedMount("bind", source, target, True, "rprivate"))
        if (
            raw.get("tmpfs")
            or len(mounts) != len(isolation[name].mounts)
            or set(mounts) != set(isolation[name].mounts)
        ):
            raise ActivationError("activation_model_mount")
        # Paths through .compose.env, generation roots and unapproved binds are never inferred.
        if any(
            m.kind == "bind"
            and m.source.startswith(str(generation))
            and m.source.endswith(".compose.env")
            for m in mounts
        ):
            raise ActivationError("activation_model_mount")


def validate_existing_volumes(
    host: LocalDocker, isolation: dict[str, IsolationPlan], project: str, deadline: float
) -> None:
    """Refuse existing remote/unowned volume backends before Docker can mount them."""
    names = sorted(
        {m.source for spec in isolation.values() for m in spec.mounts if m.kind == "volume"}
    )
    for name in names:
        raw = host.command(
            (
                "volume",
                "ls",
                "--filter",
                "name=^" + re.escape(name) + "$",
                "--format",
                "{{json .Name}}",
            ),
            deadline,
        )
        found = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if not found:
            continue  # Approved final model permits only creation of local, no-option volumes.
        if found != [name]:
            raise ActivationError("activation_volume_provenance")
        raw = host.command(
            (
                "volume",
                "inspect",
                "--format",
                '{"Name":{{json .Name}},"Driver":{{json .Driver}},"Scope":{{json .Scope}},'
                '"Options":{{json .Options}},'
                '"Project":{{json (index .Labels "com.docker.compose.project")}}}',
                name,
            ),
            deadline,
        )
        volume = json.loads(raw, object_pairs_hook=unique_object)
        if (
            not isinstance(volume, dict)
            or volume.get("Name") != name
            or volume.get("Driver") != "local"
            or volume.get("Scope") != "local"
            or volume.get("Options") not in (None, {})
            or volume.get("Project") != project
        ):
            raise ActivationError("activation_volume_provenance")


def controller_prerequisites() -> None:
    if os.geteuid() != 0:
        raise ActivationError("activation_root_required")
    group = Path("/proc/self/cgroup").read_text().strip()
    if group != "0::/system.slice/sbam-stack.service":
        raise ActivationError("activation_controller_cgroup")
    controls = CONTROL
    if (controls / "memory.swap.max").read_text().strip() != "0" or (
        controls / "memory.swap.current"
    ).read_text().strip() != "0":
        raise ActivationError("activation_controller_swap")
    for directory in (ROOT, GATES, STATE):
        info = directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != 0
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise ActivationError("activation_state_directory")


def internal_fetch(config: Path, expected_hash: str, credentials: Path) -> None:
    """Called only with a private pipe by the controller; never emits values to a terminal."""
    controller_prerequisites()
    if not stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode):
        raise ActivationError("activation_private_transport_required")
    data, digest = policy(config)
    if digest != expected_hash:
        raise ActivationError("activation_policy_changed")
    pub = publisher()
    material = Credentials(
        pub.private_file(credentials / "openbao-role-id", credential=True).strip(),
        pub.private_file(credentials / "openbao-secret-id", credential=True).strip(),
    )
    bundle = deliver(
        Vault("https://127.0.0.1:8200"),
        data["environment"],
        material,
        set(data["secret_names"]),
        set(data["setting_names"]),
    )
    raw = json.dumps(
        {
            "schema": 1,
            "version": bundle.version,
            "secrets": dict(bundle.secrets),
            "settings": bundle.settings,
            "revoked": True,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    if len(raw) > 1024 * 1024:
        raise ActivationError("activation_bundle_limit")
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()


class HostAdapter:
    """Concrete component wiring; protected policy is an independently approved release recipe."""

    def __init__(self, config: Path, credentials: Path, cleanup_deadline: float) -> None:
        self.config, self.credentials, self.cleanup_deadline = (
            config,
            credentials,
            cleanup_deadline,
        )
        self.data, self.policy_hash = policy(config)
        self.activation = uuid.uuid4().hex
        self.pub = publisher()
        self.release_dir = Path("/opt/sbam/releases") / self.data["release"]
        self.previous: dict[str, str] = {}
        self.runtime: DockerActivation | None = None
        self.gated: GatedActivation | None = None
        self.gates: ActivationGates | None = None
        self.release: ReleasePlan | None = None
        self.prior_loaded = False
        self.commands = UnitCommands()

    @contextmanager
    def lock(self) -> Iterator[None]:
        controller_prerequisites()
        self.pub.protected_mount(
            ROOT,
            Path("/proc/self/mountinfo").read_text(),
            Path("/proc/1/mountinfo").read_text(),
        )
        with self.pub.activation_lock(ROOT):
            yield

    def invalidate(self, deadline: float) -> None:
        ready = ROOT / "ready.json"
        if os.path.lexists(ready):
            trusted(ready, 1024 * 1024)
            ready.unlink()
        barrier = STATE / "reconciliation-required.json"
        if os.path.lexists(barrier):
            read_json(barrier)
            raise ActivationError("activation_reconciliation_required")
        uncertain_command = STATE / "command-uncertain.json"
        if os.path.lexists(uncertain_command):
            read_json(uncertain_command)
            raise ActivationError("activation_reconciliation_required")
        active = STATE / "active.json"
        failure = STATE / "failure.json"
        if failure.exists():
            previous_failure = read_json(failure)
            if self._needs_reconciliation(previous_failure):
                raise ActivationError("activation_reconciliation_required")
        pending = STATE / "attempt.json"
        if pending.exists():
            attempt = read_json(pending)
            if attempt.get("state") != "COMMITTED" and attempt.get("activation") != self.activation:
                raise ActivationError("activation_reconciliation_required")
        if active.exists() and not self.prior_loaded:
            prior = read_json(active)
            if prior.get("project") != self.data["project"] or not isinstance(
                prior.get("services"), dict
            ):
                raise ActivationError("activation_previous_receipt")
            self.previous = dict(prior["services"])
        self.prior_loaded = True

    def preflight(self, deadline: float) -> ReleasePlan:
        self.commands(
            ("/usr/bin/python3", "-I", str(PACKAGE / "openbao_host.py")),
            cwd=PACKAGE,
            env={"PATH": "/usr/bin:/bin"},
            deadline=deadline,
            cleanup_deadline=self.cleanup_deadline,
            output_limit=4096,
        )
        if policy(self.config)[1] != self.policy_hash:
            raise ActivationError("activation_policy_changed")
        for name, digest in self.data["files"].items():
            relative = Path(name)
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            ):
                raise ActivationError("activation_release_manifest")
            if (
                hashlib.sha256(trusted(self.release_dir / relative, 8 * 1024 * 1024)[0]).hexdigest()
                != digest
            ):
                raise ActivationError("activation_release_changed")
        if not {"release.env", "deployment-receipt.json"} <= self.data["files"].keys():
            raise ActivationError("activation_release_manifest")
        receipt = read_json(self.release_dir / "deployment-receipt.json")
        result = release_plan(
            self.data["release"],
            self.data["environment"],
            tuple(self.data["profiles"]),
            set(self.data["available_profiles"]),
            trusted(self.release_dir / "release.env", 65536)[0].decode(),
            receipt,
            bootstrap=receipt.get("result") == "approved-bootstrap",
        )
        if not set(result.files) <= self.data["files"].keys():
            raise ActivationError("activation_release_manifest")
        # Require the independently approved command/image/mount recipe to be receipt-bound.
        approved = {
            key: self.data[key] for key in ("service_images", "starts", "isolation", "bindings")
        }
        if (
            receipt.get("activation_recipe_sha256")
            != hashlib.sha256(
                json.dumps(approved, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
        ):
            raise ActivationError("activation_unapproved_recipe")
        for file in (
            "host_activation.py",
            "activation-gate.sh",
            "sbam-sync-secrets.py",
            "openbao_host.py",
            "openbao_runtime.py",
            "owned_command.py",
            "activation_gate.py",
            "activation_verifier.py",
            "gated_activation.py",
            "docker_activation.py",
            "boot_policy.py",
            "boot_controller.py",
            "compose_planner.py",
            "consumer_runtime.py",
            "runtime_isolation.py",
        ):
            trusted(PACKAGE / file, 1024 * 1024)
        self.release = result
        return result

    def stage(self, release: ReleasePlan, deadline: float) -> Publication:
        result = self.commands(
            (
                "/usr/bin/python3",
                "-I",
                str(PACKAGE / "host_activation.py"),
                "--internal-fetch",
                "--config",
                str(self.config),
                "--policy-hash",
                self.policy_hash,
            ),
            cwd=PACKAGE,
            env={
                "PATH": "/usr/bin:/bin",
                "CREDENTIALS_DIRECTORY": str(self.credentials),
            },
            deadline=deadline,
            cleanup_deadline=self.cleanup_deadline,
        )
        payload = json.loads(result.stdout, object_pairs_hook=unique_object)
        if (
            not isinstance(payload, dict)
            or set(payload) != {"schema", "version", "secrets", "settings", "revoked"}
            or type(payload["schema"]) is not int
            or payload["schema"] != 1
            or payload["revoked"] is not True
        ):
            raise ActivationError("activation_bundle_transport")
        if (
            type(payload["version"]) is not int
            or payload["version"] < 1
            or not isinstance(payload["secrets"], dict)
            or set(payload["secrets"]) != set(self.data["secret_names"])
            or any(
                not isinstance(v, str)
                or not v
                or any(c in v for c in "\r\n\0")
                or len(v.encode()) > 65536
                for v in payload["secrets"].values()
            )
            or not isinstance(payload["settings"], str)
            or "\0" in payload["settings"]
        ):
            raise ActivationError("activation_bundle_transport")
        bundle = Bundle(payload["version"], payload["secrets"], payload["settings"])
        generation = self.pub.stage(bundle, ROOT)
        return Publication(bundle.version, generation)

    def plan(self, release: ReleasePlan, publication: Publication, deadline: float) -> ConsumerPlan:
        planned = plan_compose(
            release,
            release_dir=self.release_dir,
            generation=publication.generation,
            scratch=ROOT,
            project=self.data["project"],
            secret_names=set(self.data["secret_names"]),
            approved_service_images=self.data["service_images"],
            runner=self.commands,
            deadline=deadline,
            cleanup_deadline=self.cleanup_deadline,
        )
        specs = {
            name: ServiceStart(
                raw["kind"],
                tuple(raw["command"]),
                raw["uid"],
                raw["gid"],
                raw["dependencies"],
                raw.get("ingress", False),
                tuple(raw.get("readiness", ())),
            )
            for name, raw in self.data["starts"].items()
        }
        if set(specs) != set(planned.consumers.services):
            raise ActivationError("activation_start_inventory")
        self.gates = ActivationGates(GATES, self.activation)
        for name, spec in specs.items():
            self.gates.prepare(name, spec.uid, spec.gid)
        overlay = render_gated_overlay(planned.overlay, specs, self.gates, publication.generation)
        overlay_path = publication.generation / f"activation-{self.activation}.json"
        fd = os.open(overlay_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(overlay)
                stream.flush()
                os.fsync(fd)
        finally:
            os.close(fd)
        isolation: dict[str, IsolationPlan] = {}
        for name, raw in self.data["isolation"].items():
            mounts = []
            for item in raw["mounts"]:
                source = item["source"]
                if source.startswith("@GEN@/"):
                    source = str(publication.generation / source[6:])
                mounts.append(
                    ApprovedMount(
                        item["kind"],
                        source,
                        item["target"],
                        item["readonly"],
                        item.get("propagation", ""),
                    )
                )
            mounts.extend(
                (
                    ApprovedMount(
                        "bind",
                        str(PACKAGE / "activation-gate.sh"),
                        "/sbam/activation-gate.sh",
                        True,
                        "rprivate",
                    ),
                    ApprovedMount(
                        "bind",
                        str(self.gates.gates[name].path),
                        "/sbam/activation-control",
                        False,
                        "rprivate",
                    ),
                )
            )
            isolation[name] = IsolationPlan(
                tuple(mounts), raw["network_mode"], raw["readonly_root"]
            )
        bindings = {
            name: {target: publication.generation / source for target, source in items.items()}
            for name, items in self.data["bindings"].items()
        }
        client = ROOT / "docker-client"
        client.mkdir(mode=0o700, exist_ok=True)
        if (
            client.is_symlink()
            or client.stat().st_uid != 0
            or stat.S_IMODE(client.stat().st_mode) != 0o700
            or list(client.iterdir())
        ):
            raise ActivationError("activation_docker_client_directory")
        host = LocalDocker(self.release_dir, client, self.cleanup_deadline, runner=self.commands)
        verifier = RunningVerifier(
            host,
            planned.consumers,
            project=self.data["project"],
            activation=self.activation,
            isolation=isolation,
            bindings=bindings,
        )
        self.runtime = DockerActivation(
            host,
            release,
            planned.consumers,
            project=self.data["project"],
            activation=self.activation,
            release_dir=self.release_dir,
            overlay=overlay_path,
            previous=self.previous,
            verifier=verifier,
        )
        args = self.runtime.compose_arguments(())
        resolved = host.command(
            (*args[: -len(planned.consumers.services)], "config", "--format", "json"),
            deadline,
            environment={**release.images, "SBAM_SECRETS_DIR": str(publication.generation)},
        )
        validate_model(
            json.loads(resolved, object_pairs_hook=unique_object),
            specs,
            isolation,
            publication.generation,
            self.activation,
        )
        validate_existing_volumes(host, isolation, self.data["project"], deadline)
        self.gated = GatedActivation(self.runtime, self.gates, specs, verifier, self._proof)
        return planned.consumers

    def _proof(self, proof: Any) -> None:
        name = proof.held.service if isinstance(proof, CompletedJob) else proof.service
        directory = STATE / self.activation
        directory.mkdir(mode=0o700, exist_ok=True)
        atomic_json(
            directory
            / (name + ("-complete.json" if isinstance(proof, CompletedJob) else "-held.json")),
            asdict(proof),
        )

    def quiesce(self, activation: Activation, deadline: float) -> None:
        if self.runtime is None:
            raise ActivationError("activation_missing_plan")
        atomic_json(STATE / "attempt.json", self._receipt(activation, "ATTEMPTING"))
        self.runtime.quiesce(deadline)

    def recreate(self, activation: Activation, deadline: float) -> None:
        if self.gated is None:
            raise ActivationError("activation_missing_plan")
        self.gated.recreate(deadline)

    def verify(self, activation: Activation, deadline: float) -> None:
        if self.gated is None:
            raise ActivationError("activation_missing_plan")
        self.gated.verify(deadline)

    def _receipt(self, activation: Activation, state: str) -> dict[str, Any]:
        return {
            "schema": 1,
            "scope": "hosting-activation",
            "state": state,
            "activation": self.activation,
            "project": self.data["project"],
            "release": activation.release.release,
            "policy_sha256": self.policy_hash,
            "generation": str(activation.publication.generation),
            "version": activation.publication.version,
            "services": dict(self.runtime.created) if self.runtime else {},
            "ingress": [
                name for name, spec in self.data["starts"].items() if spec.get("ingress", False)
            ],
            "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        }

    def ready(self, activation: Activation, deadline: float) -> None:
        barrier = STATE / "reconciliation-required.json"
        if os.path.lexists(barrier):
            read_json(barrier)
            raise ActivationError("activation_reconciliation_required")
        if self.commands.uncertain:
            raise ActivationError("activation_controller_children_uncertain")
        if self.gates is None:
            raise ActivationError("activation_missing_plan")
        self.gates.close_all()
        atomic_json(STATE / "active.json", self._receipt(activation, "OWNED"))
        atomic_json(ROOT / "ready.json", self._receipt(activation, "VERIFIED"))
        atomic_json(STATE / "attempt.json", self._receipt(activation, "COMMITTED"))

    def stop_owned(self, activation: Activation, deadline: float) -> None:
        primary: BaseException | None = None
        try:
            if self.runtime is not None:
                self.runtime.stop_owned(deadline)
        except BaseException as error:  # preserve initiating failure through cleanup
            primary = error
        try:
            if self.gates is not None:
                self.gates.close_all()
        except BaseException:  # preserve primary and redact close failure
            if primary is None:
                raise ActivationError("activation_gate_cleanup_uncertain") from None
        if primary is not None:
            raise primary

    @staticmethod
    def _needs_reconciliation(failure: dict[str, Any]) -> bool:
        return bool(
            failure.get("daemon_uncertain") is True
            or failure.get("command_cleanup_uncertain") is True
            or failure.get("gate_cleanup_uncertain") is True
            or failure.get("publication_uncertain") is True
            or failure.get("cleanup_errors")
        )

    def _retain_first_fault(self, failure: dict[str, Any]) -> None:
        """Protected activation lock is held. Never replace a retained first fault.

        This is a refusal barrier, not a recovery permit or a claim effects were undone.
        Preserve complete original nonsecret attempt identity before later diagnostic writes.
        """
        barrier = STATE / "reconciliation-required.json"
        if os.path.lexists(barrier):
            read_json(barrier)
            return
        if not self._needs_reconciliation(failure):
            return
        pending = STATE / "attempt.json"
        atomic_json(
            barrier,
            {
                "schema": 1,
                "state": "RECONCILIATION_REQUIRED",
                "first_failure": failure,
                "attempt": read_json(pending) if os.path.lexists(pending) else None,
            },
        )

    def record_failure(self, outcome: Outcome, deadline: float) -> None:
        gate_error = False
        try:
            if self.gates is not None:
                self.gates.close_all()
        except BaseException:  # persist cleanup uncertainty
            gate_error = True
        failure = {
            "schema": 1,
            "activation": self.activation,
            "state": outcome.state,
            "error": outcome.error,
            "cleanup_errors": list(outcome.cleanup_errors),
            "publication_uncertain": outcome.publication_uncertain,
            "gate_cleanup_uncertain": gate_error,
            "command_cleanup_uncertain": self.commands.uncertain,
            "daemon_uncertain": (self.runtime.creation_uncertain if self.runtime else False),
            "generation": (str(outcome.staged.generation) if outcome.staged else None),
            "services": dict(self.runtime.created) if self.runtime else {},
        }
        previous = STATE / "failure.json"
        if os.path.lexists(previous):
            self._retain_first_fault(read_json(previous))
        self._retain_first_fault(failure)
        atomic_json(previous, failure)
        pending = STATE / "attempt.json"
        if pending.exists() and read_json(pending).get("activation") == self.activation:
            atomic_json(
                pending,
                {
                    "schema": 1,
                    "activation": self.activation,
                    "state": "RECONCILIATION_REQUIRED",
                },
            )
        if gate_error:
            raise ActivationError("activation_gate_cleanup_uncertain")


def stop_receipt(deadline: float) -> None:
    commands = UnitCommands()
    try:
        _stop_receipt(deadline, commands)
    except BaseException:
        if commands.uncertain:
            try:
                atomic_json(
                    STATE / "command-uncertain.json",
                    {
                        "schema": 1,
                        "state": "RECONCILIATION_REQUIRED",
                        "command_cleanup_uncertain": True,
                    },
                )
            except Exception:
                # Keep the initiating error; never log a private OS/provider diagnostic.
                print("Hosting stop: metadata_write_uncertain", file=sys.stderr)
        raise


def _stop_receipt(deadline: float, commands: UnitCommands) -> None:
    """Stop committed ownership without requiring the next policy to match.

    Uncertain attempts need explicit recovery, never an automatic stop/retry.
    """
    pub = publisher()
    with pub.activation_lock(ROOT):
        ready = ROOT / "ready.json"
        if os.path.lexists(ready):
            trusted(ready, 1024 * 1024)
            ready.unlink()
        receipt, attempt = read_json(STATE / "active.json"), read_json(STATE / "attempt.json")
        if (
            attempt.get("state") != "COMMITTED"
            or attempt.get("activation") != receipt.get("activation")
            or receipt.get("state") != "OWNED"
            or not isinstance(receipt.get("project"), str)
            or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", receipt["project"]) is None
            or not isinstance(receipt.get("services"), dict)
            or not isinstance(receipt.get("activation"), str)
            or re.fullmatch(r"[0-9a-f]{32}", receipt["activation"]) is None
        ):
            raise ActivationError("activation_reconciliation_required")
        services = receipt["services"]
        if (
            not services
            or len(services) > 128
            or any(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", name) is None for name in services)
            or any(
                not isinstance(c, str) or re.fullmatch(r"[0-9a-f]{64}", c) is None
                for c in services.values()
            )
            or len(set(services.values())) != len(services)
        ):
            raise ActivationError("activation_previous_receipt")
        host = LocalDocker(
            PACKAGE,
            ROOT / "docker-client",
            deadline,
            runner=commands,
        )

        def verify_inventory() -> None:
            actual = host.inventory(receipt["project"], deadline)
            if set(actual) != set(services.values()):
                raise ActivationError("activation_inventory_changed")
            for service, container in services.items():
                row = actual[container]
                labels = row.get("Config", {}).get("Labels", {})
                if (
                    row.get("Id") != container
                    or labels.get("com.docker.compose.project") != receipt["project"]
                    or labels.get("com.docker.compose.service") != service
                    or labels.get("com.docker.compose.oneoff") not in ("False", "false")
                    or labels.get("org.sbam.activation") != receipt["activation"]
                    or labels.get("org.sbam.generation") != receipt.get("generation")
                ):
                    raise ActivationError("activation_inventory_changed")

        verify_inventory()
        ingress = receipt.get("ingress")
        if not isinstance(ingress, list) or any(
            not isinstance(n, str) or n not in services for n in ingress
        ):
            raise ActivationError("activation_previous_receipt")
        order = sorted(services, key=lambda n: n not in ingress)
        for service in order:
            verify_inventory()
            host.command(("container", "stop", services[service]), deadline)
        verify_inventory()
        for row in host.inventory(receipt["project"], deadline).values():
            state = row.get("State", {})
            if state.get("Running") is not False or state.get("Restarting") is not False:
                raise ActivationError("activation_cleanup_incomplete")
        atomic_json(
            STATE / "stopped.json",
            {"schema": 1, "activation": receipt["activation"], "state": "STOPPED"},
        )


def main() -> int:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--internal-fetch", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--policy-hash", default="", help=argparse.SUPPRESS)
    args = parser.parse_args()
    controller_prerequisites()
    if args.stop:
        if args.internal_fetch:
            raise ActivationError("activation_invalid_command")
        stop_receipt(time.monotonic() + 60)
        print("Hosting activation: STOPPED")
        return 0
    credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
    if credentials != Path("/run/credentials/sbam-stack.service"):
        raise ActivationError("activation_credentials_directory")
    if args.internal_fetch:
        internal_fetch(args.config, args.policy_hash, credentials)
        return 0
    adapter = HostAdapter(args.config, credentials, time.monotonic() + 600)
    outcome = activate(adapter, timeout=600, cleanup_budget=30)
    print(
        json.dumps(
            {
                "scope": "hosting-activation",
                "state": outcome.state,
                "error": outcome.error,
                "cleanup_errors": outcome.cleanup_errors,
                "publication_uncertain": outcome.publication_uncertain,
            }
        )
    )
    return 0 if outcome.state == "READY" else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        Exception,  # redact private provider and command diagnostics
        KeyboardInterrupt,
    ):
        print("Hosting activation failed: activation_unavailable", file=sys.stderr)
        raise SystemExit(1) from None
