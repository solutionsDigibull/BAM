"""Pure actual-container metadata comparison; expected inventory provenance is external."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any


class IsolationError(ValueError):
    """Fixed diagnostic codes only; never echo raw Docker metadata."""


def absolute(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= 4096
        and value.startswith("/")
        and not value.startswith("//")
        and "\x00" not in value
        and str(PurePosixPath(value)) == value
        and ".." not in PurePosixPath(value).parts
    )


@dataclass(frozen=True)
class ApprovedMount:
    kind: str
    source: str
    target: str
    readonly: bool
    propagation: str = ""

    def __post_init__(self) -> None:
        if (
            not isinstance(self.kind, str)
            or self.kind not in {"bind", "volume", "tmpfs"}
            or not isinstance(self.source, str)
            or not isinstance(self.propagation, str)
            or not absolute(self.target)
            or self.target == "/"
            or type(self.readonly) is not bool
            or (
                self.kind == "bind"
                and (not absolute(self.source) or self.propagation != "rprivate")
            )
            or (
                self.kind == "volume"
                and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,254}", self.source) is None
            )
            or (self.kind == "tmpfs" and self.source != "")
            or (self.kind != "bind" and self.propagation != "")
        ):
            raise IsolationError("isolation_invalid_inventory")
        # Approval cannot legalize sensitive broad binds or namespace shadowing.
        target = PurePosixPath(self.target)
        if any(
            target == PurePosixPath(p) or target.is_relative_to(p)
            for p in ("/proc", "/sys", "/dev")
        ) or any(PurePosixPath(p).is_relative_to(target) for p in ("/run/secrets",)):
            raise IsolationError("isolation_invalid_inventory")
        if self.kind == "bind":
            source = PurePosixPath(self.source)
            if any(
                source.is_relative_to(p) or PurePosixPath(p).is_relative_to(source)
                for p in ("/proc", "/sys", "/dev", "/etc/sbam", "/var/run")
            ) or source.name in {"docker.sock", "containerd.sock"}:
                raise IsolationError("isolation_invalid_inventory")
            if PurePosixPath("/run/sbam").is_relative_to(source):
                raise IsolationError("isolation_invalid_inventory")
            if source.is_relative_to("/run/sbam") and (
                re.fullmatch(r"/run/sbam/v[1-9][0-9]*-[0-9a-f]{32}/[a-z][a-z0-9_]*", self.source)
                is None
                or target.parent != PurePosixPath("/run/secrets")
                or not self.readonly
            ):
                raise IsolationError("isolation_invalid_inventory")
        if target.is_relative_to("/run/secrets") and (
            self.kind != "bind"
            or not self.source.startswith("/run/sbam/")
            or target.parent != PurePosixPath("/run/secrets")
            or not self.readonly
        ):
            raise IsolationError("isolation_invalid_inventory")


@dataclass(frozen=True)
class IsolationPlan:
    mounts: tuple[ApprovedMount, ...]
    network_mode: str
    readonly_root: bool

    def __post_init__(self) -> None:
        mounts = tuple(self.mounts)
        if (
            len(mounts) > 128
            or any(type(mount) is not ApprovedMount for mount in mounts)
            or len({mount.target for mount in mounts}) != len(mounts)
            or type(self.readonly_root) is not bool
            or not isinstance(self.network_mode, str)
            or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,254}", self.network_mode) is None
            or self.network_mode == "host"
        ):
            raise IsolationError("isolation_invalid_inventory")
        object.__setattr__(self, "mounts", mounts)


def verify_isolation(plan: IsolationPlan, actual: Mapping[str, Any]) -> None:
    """Compare trusted expected inventory to redacted inspect subset; no I/O or readiness."""
    try:
        _verify(plan, actual)
    except IsolationError:
        raise
    except (TypeError, ValueError, KeyError, AttributeError):
        raise IsolationError("isolation_invalid_metadata") from None


def _verify(plan: IsolationPlan, actual: Mapping[str, Any]) -> None:
    config = actual.get("HostConfig")
    if not isinstance(config, dict):
        raise IsolationError("isolation_invalid_metadata")
    if (
        config.get("Privileged") is not False
        or config.get("CapDrop") != ["ALL"]
        or any(
            config.get(key) not in (None, [])
            for key in ("CapAdd", "Devices", "DeviceRequests", "DeviceCgroupRules", "VolumesFrom")
        )
        or config.get("SecurityOpt")
        not in (
            ["no-new-privileges"],
            ["no-new-privileges:true"],
        )
        or config.get("ReadonlyRootfs") is not plan.readonly_root
    ):
        raise IsolationError("isolation_privilege")
    if (
        config.get("PidMode") != ""
        or config.get("UTSMode") != ""
        or config.get("UsernsMode") != ""
        or config.get("IpcMode") != "private"
        or config.get("CgroupnsMode") != "private"
        or config.get("NetworkMode") != plan.network_mode
    ):
        raise IsolationError("isolation_namespace")
    raw = actual.get("Mounts")
    if not isinstance(raw, list) or len(raw) > 128:
        raise IsolationError("isolation_mounts")
    expected = {mount.target: mount for mount in plan.mounts}
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise IsolationError("isolation_mounts")
        target = entry.get("Destination")
        if not isinstance(target, str) or target in seen or target not in expected:
            raise IsolationError("isolation_mounts")
        seen.add(target)
        mount = expected[target]
        source = entry.get("Name") if mount.kind == "volume" else entry.get("Source", "")
        if (
            entry.get("Type") != mount.kind
            or source != mount.source
            or type(entry.get("RW")) is not bool
            or entry["RW"] is not (not mount.readonly)
            or entry.get("Propagation", "") != mount.propagation
            or (mount.kind == "volume" and entry.get("Driver") != "local")
        ):
            raise IsolationError("isolation_mounts")
    if seen != set(expected):
        raise IsolationError("isolation_mounts")
