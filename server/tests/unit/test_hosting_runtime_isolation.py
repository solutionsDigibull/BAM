"""ISOLATION-T01..T04: actual metadata faults, no Docker or secret reads."""

import importlib
import sys
from copy import deepcopy
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
iso = importlib.import_module("runtime_isolation")
GEN = "/run/sbam/v1-" + "a" * 32


@pytest.fixture
def sample() -> Any:
    mounts = [
        iso.ApprovedMount(
            "bind", GEN + "/otp_hmac_key", "/run/secrets/otp_hmac_key", True, "rprivate"
        ),
        iso.ApprovedMount("volume", "sbam_storage", "/data", False),
        iso.ApprovedMount("tmpfs", "", "/scratch", False),
    ]
    actual = {
        "HostConfig": {
            "Privileged": False,
            "CapDrop": ["ALL"],
            "CapAdd": None,
            "Devices": [],
            "DeviceRequests": None,
            "DeviceCgroupRules": None,
            "VolumesFrom": None,
            "SecurityOpt": ["no-new-privileges"],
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
                "Source": GEN + "/otp_hmac_key",
                "Destination": "/run/secrets/otp_hmac_key",
                "RW": False,
                "Propagation": "rprivate",
            },
            {
                "Type": "volume",
                "Name": "sbam_storage",
                "Source": "/var/lib/docker/volumes/sbam_storage/_data",
                "Driver": "local",
                "Destination": "/data",
                "RW": True,
            },
            {"Type": "tmpfs", "Destination": "/scratch", "RW": True},
        ],
    }
    return iso.IsolationPlan(mounts, "sbam_internal", True), actual


def test_isolation_t01_complete_inventory(sample: Any) -> None:
    plan, actual = sample
    iso.verify_isolation(plan, actual)
    actual["HostConfig"]["SecurityOpt"] = ["no-new-privileges:true"]
    iso.verify_isolation(plan, actual)


@pytest.mark.parametrize(
    "field,value",
    [
        ("Privileged", True),
        ("Privileged", 0),
        ("CapDrop", None),
        ("CapAdd", ["SYS_ADMIN"]),
        ("Devices", [{"PathOnHost": "/dev/mem"}]),
        ("DeviceRequests", [{}]),
        ("DeviceCgroupRules", ["a *:* rwm"]),
        ("VolumesFrom", ["foreign"]),
        ("SecurityOpt", []),
        ("SecurityOpt", ["no-new-privileges", "seccomp=unconfined"]),
        ("ReadonlyRootfs", False),
        ("Devices", {}),
    ],
)
def test_isolation_t02_alternate_privilege(sample: Any, field: str, value: Any) -> None:
    plan, actual = sample
    actual["HostConfig"][field] = value
    with pytest.raises(iso.IsolationError, match=r"^isolation_privilege$"):
        iso.verify_isolation(plan, actual)


@pytest.mark.parametrize(
    "field,value",
    [
        ("PidMode", "host"),
        ("PidMode", "container:foreign"),
        ("IpcMode", "host"),
        ("IpcMode", "shareable"),
        ("UTSMode", "host"),
        ("UsernsMode", "host"),
        ("CgroupnsMode", "host"),
        ("NetworkMode", "host"),
        ("NetworkMode", "container:foreign"),
        ("NetworkMode", "foreign_network"),
        ("PidMode", None),
    ],
)
def test_isolation_t02_shared_namespace(sample: Any, field: str, value: Any) -> None:
    plan, actual = sample
    actual["HostConfig"][field] = value
    with pytest.raises(iso.IsolationError, match=r"^isolation_namespace$"):
        iso.verify_isolation(plan, actual)


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "extra",
        "duplicate",
        "source",
        "type",
        "target",
        "rw",
        "propagation",
        "volume",
        "driver",
        "malformed",
        "rw_integer",
    ],
)
def test_isolation_t03_mount_substitution(sample: Any, kind: str) -> None:
    plan, actual = sample
    entries = actual["Mounts"]
    if kind == "missing":
        entries.pop()
    elif kind in {"extra", "duplicate"}:
        entries.append(deepcopy(entries[0]))
        if kind == "extra":
            entries[-1]["Destination"] = "/extra"
    elif kind == "volume":
        entries[1]["Name"] = "foreign"
    elif kind == "driver":
        entries[1]["Driver"] = "nfs"
    elif kind == "malformed":
        entries[0] = "synthetic-private"
    else:
        key, value = {
            "source": ("Source", GEN + "/another_key"),
            "type": ("Type", "volume"),
            "target": ("Destination", "/run/secrets/foreign"),
            "rw": ("RW", True),
            "rw_integer": ("RW", 0),
            "propagation": ("Propagation", "rshared"),
        }[kind]
        entries[0][key] = value
    with pytest.raises(iso.IsolationError, match=r"^isolation_mounts$"):
        iso.verify_isolation(plan, actual)


@pytest.mark.parametrize(
    "source,target",
    [
        ("/", "/host"),
        ("/run", "/host"),
        ("/run/sbam", "/host"),
        (GEN, "/host"),
        (GEN + "/.compose.env", "/settings"),
        ("/var/run/docker.sock", "/socket"),
        ("/proc", "/host"),
        ("/safe", "/run"),
        ("/safe", "/run/secrets"),
        ("/safe", "/proc/custom"),
        ("/safe", "/run/secrets/key"),
        (GEN + "/key", "/run/secrets/sub/key"),
        ("/safe/../foreign", "/data"),
    ],
)
def test_isolation_t04_unsafe_inventory(source: str, target: str) -> None:
    with pytest.raises(iso.IsolationError, match=r"^isolation_invalid_inventory$"):
        iso.ApprovedMount("bind", source, target, True, "rprivate")


@pytest.mark.parametrize(
    "source,target",
    [
        ("//", "/data"),
        ("//proc", "/data"),
        ("//proc/self", "/data"),
        ("//sys", "/data"),
        ("//dev/mem", "/data"),
        ("//etc/sbam/config", "/data"),
        ("//var/run/docker.sock", "/data"),
        ("//run/sbam", "/data"),
        ("/" + GEN + "/key", "/data"),
        ("//srv/public", "/data"),
        ("/srv/public", "//"),
        ("/srv/public", "//proc/custom"),
        ("/srv/public", "//run/secrets"),
        ("/srv/public", "//run/secrets/key"),
    ],
)
def test_isolation_t04_double_slash_rejected(source: str, target: str) -> None:
    with pytest.raises(iso.IsolationError, match=r"^isolation_invalid_inventory$"):
        iso.ApprovedMount("bind", source, target, True, "rprivate")


def test_isolation_t04_single_slash_bind_accepted() -> None:
    mount = iso.ApprovedMount("bind", "/srv/public", "/data", True, "rprivate")
    assert mount.source == "/srv/public"
    assert mount.target == "/data"


def test_isolation_t04_immutable_snapshot(sample: Any) -> None:
    plan, _ = sample
    incoming = list(plan.mounts)
    frozen = iso.IsolationPlan(incoming, "sbam_internal", True)
    incoming.clear()
    assert len(frozen.mounts) == 3
    with pytest.raises(FrozenInstanceError):
        frozen.mounts[0].target = "/changed"
    with pytest.raises(iso.IsolationError):
        iso.IsolationPlan([*plan.mounts, plan.mounts[0]], "sbam_internal", True)
    with pytest.raises(iso.IsolationError):
        iso.IsolationPlan([], "host", True)
    with pytest.raises(iso.IsolationError):
        iso.IsolationPlan([plan.mounts[0]] * 129, "sbam_internal", True)


@pytest.mark.parametrize("actual", [{}, {"HostConfig": "synthetic-private"}, None])
def test_isolation_t04_redacted_metadata(actual: Any, sample: Any) -> None:
    plan, _ = sample
    with pytest.raises(iso.IsolationError, match=r"^isolation_invalid_metadata$") as error:
        iso.verify_isolation(plan, actual)
    assert "synthetic-private" not in str(error.value)
