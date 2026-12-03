#!/usr/bin/env python3
"""Stage a pinned OpenBao generation; this command never activates consumers or marks readiness."""

import argparse
import fcntl
import json
import os
import re
import resource
import shutil
import stat
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from openbao_runtime import Bundle, Credentials, DeliveryError, Vault, deliver

ROOT = Path("/run/sbam")
GENERATION = r"v[1-9][0-9]*-[0-9a-f]{32}"


def private_file(path: Path, *, credential: bool = False) -> str:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != 0
                or info.st_mode & (0o077 if credential else 0o022)
                or info.st_size > 65536
            ):
                raise DeliveryError("unsafe_input_file")
            raw = source.read(65537)
            if len(raw) > 65536:
                raise DeliveryError("unsafe_input_file")
            return raw.decode("utf-8")
    except (OSError, UnicodeError):
        raise DeliveryError("input_file_unavailable") from None


def mount_entry(root: Path, mountinfo: str) -> tuple[str, set[str]]:
    matches = []
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) < 10 or fields[4] != str(root):
            continue
        try:
            separator = fields.index("-")
            if fields[3] == "/" and fields[separator + 1] == "tmpfs":
                matches.append(
                    (fields[2], set(fields[5].split(",")) | set(fields[separator + 3].split(",")))
                )
        except (ValueError, IndexError):
            raise DeliveryError("unprotected_mount") from None
    if len(matches) != 1:
        raise DeliveryError("unprotected_mount")
    return matches[0]


def protected_mount(root: Path, local: str, host: str) -> None:
    info = root.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != 0
        or info.st_gid != 0
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise DeliveryError("unsafe_runtime_root")
    device = f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
    for mountinfo in (local, host):
        mounted_device, options = mount_entry(root, mountinfo)
        if mounted_device != device or not {"rw", "noswap", "nodev", "nosuid", "noexec"} <= options:
            raise DeliveryError("unprotected_mount")
    capacity = os.statvfs(root)
    if not 0 < capacity.f_blocks * capacity.f_frsize <= 16 * 1024 * 1024:
        raise DeliveryError("unbounded_mount")


@contextmanager
def activation_lock(root: Path) -> Iterator[None]:
    fd = os.open(
        root / ".activation.lock",
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
        0o600,
    )
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
        ):
            raise DeliveryError("unsafe_lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeliveryError("activation_busy") from None
        yield
    finally:
        os.close(fd)


def current_target(root: Path) -> str | None:
    destination = root / "current"
    if not os.path.lexists(destination):
        return None
    if not destination.is_symlink():
        raise DeliveryError("unsafe_current")
    name = os.readlink(destination)
    if re.fullmatch(GENERATION, name) is None:
        raise DeliveryError("unsafe_current")
    info = (root / name).lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise DeliveryError("unsafe_current")
    return name


def stage(bundle: Bundle, root: Path, gid: int = 41000) -> Path:
    """Internal: caller holds activation_lock after protected_mount and successful token revoke."""
    if (
        type(bundle.version) is not int
        or bundle.version < 1
        or type(gid) is not int
        or not 0 < gid < 2**32 - 1
        or any(re.fullmatch(r"[a-z][a-z0-9_]*", name) is None for name in bundle.secrets)
    ):
        raise DeliveryError("invalid_stage")
    current_target(root)
    generation = root / f"v{bundle.version}-{uuid.uuid4().hex}"
    generation.mkdir(mode=0o700)
    generation.chmod(0o700)
    link = root / f".{generation.name}.link"
    published = False
    try:
        for name, value in {**bundle.secrets, ".compose.env": bundle.settings}.items():
            fd = os.open(
                generation / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400
            )
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                os.fchown(output.fileno(), 0, 0 if name == ".compose.env" else gid)
                os.fchmod(output.fileno(), 0o400 if name == ".compose.env" else 0o440)
                output.write(value)
                output.flush()
                os.fsync(output.fileno())
        link.symlink_to(generation.name)
        link.replace(root / "current")
        published = True
    except BaseException:
        # Rename may succeed before Python reports an exception. An uncertain target is retained.
        try:
            published = published or os.readlink(root / "current") == generation.name
        except FileNotFoundError:
            pass
        except OSError:
            published = True
        if not published:
            shutil.rmtree(generation)
        raise
    finally:
        link.unlink(missing_ok=True)
    return generation


def prepare(environment: str, address: str, credentials: Path) -> tuple[Bundle, Path]:
    if os.geteuid() != 0:
        raise DeliveryError("root_required")
    protected_mount(
        ROOT, Path("/proc/self/mountinfo").read_text(), Path("/proc/1/mountinfo").read_text()
    )
    with activation_lock(ROOT):
        names = set(private_file(Path("/etc/sbam/secret-inventory")).split())
        approved = set(private_file(Path("/etc/sbam/compose-setting-inventory")).split())
        material = Credentials(
            private_file(credentials / "openbao-role-id", credential=True).strip(),
            private_file(credentials / "openbao-secret-id", credential=True).strip(),
        )
        bundle = deliver(Vault(address), environment, material, names, approved)
        return bundle, stage(bundle, ROOT)


def main() -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=("dev", "staging", "prod"), required=True)
    parser.add_argument("--address", default="http://127.0.0.1:8200")
    args = parser.parse_args()
    bundle, generation = prepare(
        args.environment, args.address, Path(os.environ["CREDENTIALS_DIRECTORY"])
    )
    print(
        json.dumps(
            {
                "state": "STAGED",
                "version": bundle.version,
                "generation": str(generation),
                "settings": str(generation / ".compose.env"),
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except DeliveryError as error:
        print(f"Secret staging failed: {error}", file=sys.stderr)
        sys.exit(1)
    except Exception:
        print("Secret staging failed: publication_unavailable", file=sys.stderr)
        sys.exit(1)
