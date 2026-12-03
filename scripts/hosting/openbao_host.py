"""Read-only host prerequisite gate. No init/unseal, token reads or service changes."""

import hashlib
import os
import pwd
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

from openbao_runtime import DeliveryError, Vault

VERSION = "2.7.3"
BINARY = Path("/usr/local/bin/bao")
CONFIG = Path("/etc/openbao/openbao.hcl")
DIGEST = Path("/etc/openbao/bao.sha256")
CGROUP = "/system.slice/openbao.service"
CONFIG_SHA256 = "071cb33ccecba8fa38ff99a9dcd00d8d9c4db12fef042b0953463f9a61090d0a"


def trusted(path: Path, limit: int) -> tuple[bytes, os.stat_result]:
    """Pin final descriptor; reject writable/untrusted/symlink parent traversal."""
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise DeliveryError("host_untrusted_path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != 0
            or info.st_mode & 0o022
            or info.st_size > limit
        ):
            raise DeliveryError("host_untrusted_file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            value = stream.read(limit + 1)
        if len(value) > limit:
            raise DeliveryError("host_input_size")
        return value, info
    finally:
        os.close(fd)


def process_stamp(pid: int) -> str:
    # starttime is field22; comm may contain spaces or parentheses.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    if fields[0] == "Z":
        raise DeliveryError("host_process_dead")
    return fields[19]


def verify_process(
    properties: dict[str, str],
    uid: int,
    effective_uids: list[int],
    cgroup: str,
    argv: bytes,
) -> int:
    if (
        properties.get("ActiveState") != "active"
        or properties.get("User") != "openbao"
        or properties.get("ControlGroup") != CGROUP
        or uid <= 0
        or effective_uids != [uid] * 4
        or cgroup.splitlines() != [f"0::{CGROUP}"]
        or argv != b"/usr/local/bin/bao\0server\0-config=/etc/openbao/openbao.hcl\0"
    ):
        raise DeliveryError("host_process_identity")
    pid = properties.get("MainPID", "")
    if not re.fullmatch(r"[1-9][0-9]*", pid) or int(pid) <= 1:
        raise DeliveryError("host_process_identity")
    return int(pid)


def verify_health(health: dict[str, Any]) -> None:
    if (
        health.get("initialized") is not True
        or health.get("sealed") is not False
        or health.get("standby") is not False
        or health.get("version") != VERSION
    ):
        raise DeliveryError("host_not_ready")


def verify_swap(maximum: str, current: str) -> None:
    if maximum.strip() != "0" or current.strip() != "0":
        raise DeliveryError("host_swap_not_zero")


def check() -> None:
    if os.geteuid() != 0:
        raise DeliveryError("host_root_required")
    result = subprocess.run(
        [
            "/usr/bin/systemctl",
            "show",
            "openbao.service",
            "--no-pager",
            "--property=ActiveState,MainPID,ControlGroup,User",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=3,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    properties = dict(line.split("=", 1) for line in result.stdout.splitlines())
    pid_text = properties.get("MainPID", "")
    if not re.fullmatch(r"[1-9][0-9]*", pid_text):
        raise DeliveryError("host_process_identity")
    pid = int(pid_text)
    before = process_stamp(pid)
    proc = Path(f"/proc/{pid}")
    status = (proc / "status").read_text()
    uids = [
        int(x) for x in next(s for s in status.splitlines() if s.startswith("Uid:")).split()[1:]
    ]
    verify_process(
        properties,
        pwd.getpwnam("openbao").pw_uid,
        uids,
        (proc / "cgroup").read_text(),
        (proc / "cmdline").read_bytes(),
    )
    binary, info = trusted(BINARY, 256 * 1024 * 1024)
    running = (proc / "exe").stat()
    digest = trusted(DIGEST, 65)[0].decode().strip()
    if (
        not re.fullmatch(r"[0-9a-f]{64}", digest)
        or hashlib.sha256(binary).hexdigest() != digest
        or (running.st_dev, running.st_ino) != (info.st_dev, info.st_ino)
        or hashlib.sha256(trusted(CONFIG, 65536)[0]).hexdigest() != CONFIG_SHA256
    ):
        raise DeliveryError("host_artifact_identity")
    controls = Path("/sys/fs/cgroup") / CGROUP.lstrip("/")
    verify_swap(
        (controls / "memory.swap.max").read_text(),
        (controls / "memory.swap.current").read_text(),
    )
    # Exact HTTPS loopback origin; normal TLS validation, no proxy/redirect or health overrides.
    verify_health(Vault("https://127.0.0.1:8200").request("sys/health"))
    if process_stamp(pid) != before:
        raise DeliveryError("host_process_changed")


def main() -> int:
    try:
        check()
    except DeliveryError as error:
        print(str(error))
        return 1
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        StopIteration,
        subprocess.SubprocessError,
    ):
        print("host_probe_failed")
        return 1
    print("OPENBAO_HOST_READY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
