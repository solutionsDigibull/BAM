"""Concrete bounded Compose-config transport; source provenance and activation are external."""

import json
import re
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from boot_policy import (
    ConsumerPlan,
    ReleasePlan,
    consumer_plan,
    object_map,
    secret_bindings,
    selected,
)
from openbao_runtime import unique_object
from owned_command import CommandError, CommandResult, run_command


class ComposePlanError(Exception):
    """Fixed diagnostics only; resolved environment/model values remain private."""


@dataclass(frozen=True)
class PlannedCompose:
    consumers: ConsumerPlan
    overlay: bytes = field(repr=False)


def _normalize_memory(model: dict[str, Any]) -> dict[str, Any]:
    """Compose config JSON serializes byte limits as canonical decimal strings."""
    for raw in object_map(model.get("services")).values():
        service = object_map(raw)
        locations: list[tuple[dict[str, Any], str]] = [
            (service, key) for key in ("mem_limit", "memswap_limit") if key in service
        ]
        if "deploy" in service:
            limits = object_map(
                object_map(object_map(service["deploy"]).get("resources", {})).get("limits", {})
            )
            if "memory" in limits:
                locations.append((limits, "memory"))
        for container, key in locations:
            value = container[key]
            if isinstance(value, str):
                if re.fullmatch(r"-1|0|[1-9][0-9]{0,18}", value) is None:
                    raise ComposePlanError("compose_invalid_memory")
                number = int(value)
                if number > 2**63 - 1:
                    raise ComposePlanError("compose_invalid_memory")
                container[key] = number
    return model


def _overlay(
    baseline: dict[str, Any], profiles: tuple[str, ...], generation: Path, reader_gid: int
) -> dict[str, Any]:
    services: dict[str, Any] = {}
    secrets: dict[str, Any] = {}
    for name, original in selected(baseline, profiles).items():
        protection: dict[str, Any] = {"restart": "no"}
        bindings = secret_bindings(original)
        if bindings:
            limits = object_map(
                object_map(object_map(original.get("deploy", {})).get("resources", {})).get(
                    "limits", {}
                )
            )
            memory = original.get("mem_limit", limits.get("memory"))
            if (
                type(memory) is not int
                or memory <= 0
                or ("memory" in limits and limits["memory"] != memory)
            ):
                raise ComposePlanError("compose_reader_memory")
            groups = original.get("group_add", [])
            if not isinstance(groups, list) or any(type(g) not in (str, int) for g in groups):
                raise ComposePlanError("compose_reader_groups")
            protection.update(
                mem_limit=memory,
                memswap_limit=memory,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
                group_add=list(dict.fromkeys([*(str(g) for g in groups), str(reader_gid)])),
            )
            for source, _ in bindings:
                secrets[source] = {"file": str(generation / source)}
        services[name] = protection
    return {"services": services, "secrets": secrets}


def _approved_images(
    model: dict[str, Any], profiles: tuple[str, ...], approved: Mapping[str, str]
) -> None:
    services = selected(model, profiles)
    if services.keys() != approved.keys() or any(
        not isinstance(image, str)
        or re.fullmatch(r"[a-z0-9./_:-]+@sha256:[0-9a-f]{64}", image) is None
        or services[name].get("image") != image
        for name, image in approved.items()
    ):
        raise ComposePlanError("compose_unapproved_image")


def plan_compose(
    release: ReleasePlan,
    *,
    release_dir: Path,
    generation: Path,
    scratch: Path,
    project: str,
    secret_names: set[str],
    approved_service_images: Mapping[str, str],
    deadline: float,
    cleanup_deadline: float,
    reader_gid: int = 41000,
    runner: Callable[..., CommandResult] = run_command,
) -> PlannedCompose:
    """Resolve twice, validate once; never up/down/build/pull or readiness publication.

    Caller must pin/validate protected release contents and settings before invoking this
    operation and hold the activation lock. Arbitrary Compose input is not safe input.
    """
    if (
        not isinstance(release, ReleasePlan)
        or any(
            not isinstance(path, Path)
            or not path.is_absolute()
            or str(path).startswith("//")
            or ".." in path.parts
            for path in (release_dir, generation, scratch)
        )
        or generation.parent != Path("/run/sbam")
        or re.fullmatch(r"v[1-9][0-9]*-[0-9a-f]{32}", generation.name) is None
        or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", project) is None
        or type(reader_gid) is not int
        or not 0 < reader_gid < 2**32 - 1
        or not release.files
        or any(
            not file.startswith("compose/")
            or not file.endswith(".yaml")
            or Path(file).is_absolute()
            or ".." in Path(file).parts
            for file in release.files
        )
        or not release.images
        or any(
            re.fullmatch(r"SBAM_[A-Z_]+_IMAGE", key) is None
            or re.fullmatch(r"[a-z0-9./_:-]+@sha256:[0-9a-f]{64}", value) is None
            for key, value in release.images.items()
        )
    ):
        raise ComposePlanError("compose_invalid_selection")
    env = {
        "PATH": "/usr/bin:/bin",
        "DOCKER_HOST": "unix:///var/run/docker.sock",
        "SBAM_SECRETS_DIR": str(generation),
        **release.images,
    }
    argv = [
        "/usr/bin/docker",
        "compose",
        "--ansi",
        "never",
        "--project-directory",
        str(release_dir),
        "--project-name",
        project,
        "--env-file",
        str(generation / ".compose.env"),
    ]
    for profile in release.profiles:
        argv.extend(("--profile", profile))
    for file in release.files:
        argv.extend(("--file", str(release_dir / file)))
    command_error: CommandError | None = None
    try:
        approved_images = dict(approved_service_images)
        with tempfile.TemporaryDirectory(prefix="sbam-plan-", dir=scratch) as directory:
            root = Path(directory)
            config = root / "docker-config"
            config.mkdir(mode=0o700)
            env["DOCKER_CONFIG"] = str(config)

            def resolve(extra: tuple[str, ...] = ()) -> dict[str, Any]:
                nonlocal command_error
                if time.monotonic() >= deadline:
                    raise ComposePlanError("compose_deadline")
                try:
                    result = runner(
                        (*argv, *extra, "config", "--format", "json"),
                        env=dict(env),
                        cwd=release_dir,
                        deadline=deadline,
                        cleanup_deadline=cleanup_deadline,
                        output_limit=1024 * 1024,
                    )
                except CommandError as error:
                    command_error = error
                    raise
                if time.monotonic() >= deadline:
                    raise ComposePlanError("compose_deadline")
                return _normalize_memory(
                    object_map(json.loads(result.stdout, object_pairs_hook=unique_object))
                )

            baseline = resolve()
            _approved_images(baseline, release.profiles, approved_images)
            overlay = json.dumps(
                _overlay(baseline, release.profiles, generation, reader_gid),
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            if len(overlay) > 1024 * 1024:
                raise ComposePlanError("compose_overlay_limit")
            overlay_path = root / "readers.json"
            with overlay_path.open("xb") as overlay_file:
                overlay_path.chmod(0o600)
                overlay_file.write(overlay)
            final = resolve(("--file", str(overlay_path)))
            _approved_images(final, release.profiles, approved_images)
            consumers = consumer_plan(
                baseline, final, release.profiles, generation, secret_names, reader_gid
            )
            planned = PlannedCompose(consumers, overlay)
        if time.monotonic() >= deadline:
            raise ComposePlanError("compose_deadline")
        return planned
    except CommandError:
        # This operation does not own daemon-created work. Uncertain command cleanup
        # must propagate to the activation adapter, never become a plain policy error.
        raise
    except Exception:  # noqa: BLE001 - model/settings/OS diagnostics must stay private
        if command_error is not None:
            command_error.resources_closed = False
            raise command_error from None
        raise ComposePlanError("compose_planning_failed") from None
