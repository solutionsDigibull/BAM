"""Pure boot-plan policy. Callers establish trusted file provenance and perform runtime checks."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any


class BootPolicyError(ValueError):
    """Fixed codes only: resolved configuration may contain credentials."""


def object_map(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise BootPolicyError("invalid_model")
    return value


@dataclass(frozen=True)
class ReleasePlan:
    release: str
    environment: str
    profiles: tuple[str, ...]
    files: tuple[str, ...]
    images: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "images", MappingProxyType(dict(self.images)))


def release_plan(
    release: str,
    environment: str,
    profiles: tuple[str, ...],
    available_profiles: set[str],
    manifest: str,
    receipt: dict[str, Any],
    *,
    bootstrap: bool = False,
) -> ReleasePlan:
    """Receipt is trusted deployment metadata, or explicit operator bootstrap approval."""
    if (
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", release) is None
        or environment not in {"dev", "staging", "prod"}
        or len(profiles) > 16
        or len(set(profiles)) != len(profiles)
        or any(re.fullmatch(r"[a-z][a-z0-9-]*", p) is None or p == "core" for p in profiles)
        or not set(profiles) <= available_profiles
        or ("sandbox-local" in profiles and environment != "dev")
    ):
        raise BootPolicyError("invalid_release_selection")
    try:
        encoded = manifest.encode()
    except UnicodeError:
        raise BootPolicyError("invalid_manifest") from None
    if len(encoded) > 65536:
        raise BootPolicyError("invalid_manifest")
    images: dict[str, str] = {}
    for line in manifest.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, separator, image = line.partition("=")
        if (
            not separator
            or re.fullmatch(r"SBAM_[A-Z_]+_IMAGE", name) is None
            or name in images
            or re.fullmatch(r"(?:[a-z0-9.-]+:[0-9]+/)?[a-z0-9./_-]+@sha256:[0-9a-f]{64}", image)
            is None
            or image.endswith("sha256:" + "0" * 64)
        ):
            raise BootPolicyError("invalid_manifest")
        images[name] = image
    if not images:
        raise BootPolicyError("invalid_manifest")
    receipt = object_map(receipt)
    if (
        receipt.get("release") != release
        or receipt.get("env") != environment
        or receipt.get("result") != ("approved-bootstrap" if bootstrap else "deployed")
        or receipt.get("images") != images
    ):
        raise BootPolicyError("unverified_release")
    files = ["compose/compose.yaml", "compose/compose.deploy.yaml"]
    for profile in profiles:
        files.extend(
            (
                f"compose/compose.{profile}.yaml",
                f"compose/compose.deploy.{profile}.yaml",
            )
        )
    files.append(f"compose/compose.{environment}.yaml")
    return ReleasePlan(release, environment, ("core", *profiles), tuple(files), images)


@dataclass(frozen=True)
class ConsumerPlan:
    services: tuple[str, ...]
    readers: tuple[str, ...]
    images: Mapping[str, str]
    memory: Mapping[str, int]
    generation: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "images", MappingProxyType(dict(self.images)))
        object.__setattr__(self, "memory", MappingProxyType(dict(self.memory)))


def selected(model: dict[str, Any], profiles: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    services = object_map(object_map(model).get("services"))
    result = {}
    for name, raw in services.items():
        service = object_map(raw)
        enabled = service.get("profiles", [])
        if (
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", name) is None
            or not isinstance(enabled, list)
            or any(not isinstance(profile, str) for profile in enabled)
        ):
            raise BootPolicyError("invalid_model")
        if not enabled or set(enabled).intersection(profiles):
            result[name] = service
    if not result:
        raise BootPolicyError("empty_service_inventory")
    return result


def secret_bindings(service: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    entries = service.get("secrets", [])
    if not isinstance(entries, list):
        raise BootPolicyError("invalid_secret_mount")
    result = []
    for entry in entries:
        item = object_map(entry)
        source, target = item.get("source"), item.get("target", item.get("source"))
        if (
            not isinstance(source, str)
            or re.fullmatch(r"[a-z][a-z0-9_]*", source) is None
            or not isinstance(target, str)
            or not target
            or ".." in Path(target).parts
        ):
            raise BootPolicyError("invalid_secret_mount")
        result.append((source, target))
    if len({target for _, target in result}) != len(result):
        raise BootPolicyError("invalid_secret_mount")
    return tuple(sorted(result))


def reader_safety(service: dict[str, Any], generation: Path, definitions: dict[str, Any]) -> None:
    if (
        service.get("privileged")
        or service.get("cap_add")
        or service.get("devices")
        or service.get("volumes_from")
        or service.get("use_api_socket")
        or any(
            service.get(key, []) != []
            for key in ("pre_start", "post_start", "pre_stop", "device_cgroup_rules")
        )
        or service.get("pid") not in (None, "")
        or service.get("ipc") not in (None, "", "private")
        or service.get("cgroup") not in (None, "", "private")
        or service.get("network_mode") not in (None, "", "none")
    ):
        raise BootPolicyError("reader_escape")
    volumes = service.get("volumes", [])
    if not isinstance(volumes, list):
        raise BootPolicyError("invalid_model")
    for raw in volumes:
        volume = object_map(raw)
        kind = volume.get("type")
        if kind == "tmpfs":
            continue
        if kind == "volume":
            source = volume.get("source")
            if source is None:
                continue
            if not isinstance(source, str):
                raise BootPolicyError("unsafe_reader_volume")
            definition = object_map(definitions.get(source))
            if (
                definition.get("external")
                or definition.get("driver_opts")
                or definition.get("driver", "local") != "local"
            ):
                raise BootPolicyError("unsafe_reader_volume")
            continue
        if kind != "bind":
            raise BootPolicyError("unsafe_reader_volume")
        source = volume.get("source")
        if not isinstance(source, str) or not Path(source).is_absolute():
            raise BootPolicyError("unsafe_reader_bind")
        path = Path(os.path.normpath(source))
        if (
            path == Path("/")
            or path.is_relative_to(generation.parent)
            or generation.parent.is_relative_to(path)
            or any(
                path.is_relative_to(Path(p)) or Path(p).is_relative_to(path)
                for p in ("/proc", "/sys", "/dev", "/etc/sbam", "/var/run")
            )
            or path.name in {"docker.sock", "containerd.sock"}
        ):
            raise BootPolicyError("unsafe_reader_bind")


def consumer_plan(
    baseline: dict[str, Any],
    resolved: dict[str, Any],
    profiles: tuple[str, ...],
    generation: Path,
    secret_names: set[str],
    reader_gid: int = 41000,
) -> ConsumerPlan:
    if (
        generation.parent != Path("/run/sbam")
        or re.fullmatch(r"v[1-9][0-9]*-[0-9a-f]{32}", generation.name) is None
        or any(re.fullmatch(r"[a-z][a-z0-9_]*", name) is None for name in secret_names)
        or type(reader_gid) is not int
        or not 0 < reader_gid < 2**32 - 1
    ):
        raise BootPolicyError("invalid_generation")
    before, after = selected(baseline, profiles), selected(resolved, profiles)
    if before.keys() != after.keys():
        raise BootPolicyError("service_inventory_changed")
    images: dict[str, str] = {}
    memory: dict[str, int] = {}
    definitions = object_map(resolved.get("secrets", {}))
    for name, service in after.items():
        original = before[name]
        # Compose configs are file mounts too; none are approved by this contract.
        if service.get("configs", []) != [] or original.get("configs", []) != []:
            raise BootPolicyError("unsupported_config_mount")
        image = service.get("image")
        if not isinstance(image, str) or not image or image != original.get("image"):
            raise BootPolicyError("release_image_changed")
        images[name] = image
        restart = service.get("restart", "no")
        if (
            not isinstance(restart, str)
            or re.fullmatch(r"no|on-failure(?::[1-9][0-9]*)?", restart) is None
        ):
            raise BootPolicyError("unsafe_restart")
        bindings = secret_bindings(service)
        if (
            bindings != secret_bindings(original)
            or service.get("secrets", []) != original.get("secrets", [])
            or service.get("volumes", []) != original.get("volumes", [])
        ):
            raise BootPolicyError("consumer_mounts_changed")
        groups = service.get("group_add", [])
        if not isinstance(groups, list) or (str(reader_gid) in {str(g) for g in groups}) != bool(
            bindings
        ):
            raise BootPolicyError("reader_group_mismatch")
        if not bindings:
            continue
        reader_safety(service, generation, object_map(resolved.get("volumes", {})))
        limit, swap = service.get("mem_limit"), service.get("memswap_limit")
        deploy_limit = object_map(
            object_map(object_map(service.get("deploy", {})).get("resources", {})).get("limits", {})
        ).get("memory")
        limit = deploy_limit if limit is None else limit
        if (
            type(limit) is not int
            or limit <= 0
            or type(swap) is not int
            or swap != limit
            or (
                deploy_limit is not None
                and (type(deploy_limit) is not int or deploy_limit != limit)
            )
        ):
            raise BootPolicyError("unsafe_reader_memory")
        memory[name] = limit
        for source, _ in bindings:
            definition = object_map(definitions.get(source))
            if (
                source not in secret_names
                or definition.get("file") != str(generation / source)
                or definition.get("external")
                or definition.get("environment")
            ):
                raise BootPolicyError("unpinned_secret_mount")
    return ConsumerPlan(tuple(sorted(after)), tuple(sorted(memory)), images, memory, generation)
