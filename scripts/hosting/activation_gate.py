"""Owned FIFO startup barrier; no job executes before the host's verifier succeeds."""

import fcntl
import math
import os
import re
import stat
import struct
import termios
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

from docker_activation import ActivationError


@dataclass(frozen=True)
class Gate:
    service: str
    path: Path
    uid: int
    gid: int
    entered_inode: tuple[int, int]
    release_inode: tuple[int, int]
    write_fd: int = field(repr=False)


class ActivationGates:
    """Caller pins a protected root parent and holds the complete activation lock.

    Low-level file API is testable without root. Production caller must require root,
    protected parent ownership and mount provenance before preparing service controls.
    Control files contain only an activation identity, never credentials or secret bytes.
    """

    def __init__(self, root: Path, activation: str) -> None:
        if (
            not root.is_absolute()
            or str(root).startswith("//")
            or ".." in root.parts
            or re.fullmatch(r"[0-9a-f]{32}", activation) is None
        ):
            raise ActivationError("activation_gate_input")
        info = root.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise ActivationError("activation_gate_parent")
        # Never prune another attempt implicitly. Exhaustion requires owned recovery/GC.
        if sum(1 for _ in islice(root.iterdir(), 16)) >= 16:
            raise ActivationError("activation_gate_capacity")
        self.path, self.activation = root / activation, activation
        self.path.mkdir(mode=0o700)
        self.gates: dict[str, Gate] = {}
        self.released: set[str] = set()
        self.closed: set[str] = set()

    def prepare(self, service: str, uid: int, gid: int) -> Gate:
        if (
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", service) is None
            or service in self.gates
            or len(self.gates) >= 128
            or type(uid) is not int
            or type(gid) is not int
            or not 0 < uid < 2**32 - 1
            or not 0 < gid < 2**32 - 1
        ):
            raise ActivationError("activation_gate_input")
        directory = self.path / service
        directory.mkdir(mode=0o755)
        entered = directory / "entered"
        fd = os.open(entered, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.fchown(fd, uid, gid)
            entry = os.fstat(fd)
        finally:
            os.close(fd)
        release = directory / "release"
        os.mkfifo(release, mode=0o600)
        write_fd = os.open(release, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            # Service ownership would let it chmod and self-release. It reads via
            # its group; only the host retains the already-open write descriptor.
            os.fchown(write_fd, os.geteuid(), gid)
            os.fchmod(write_fd, 0o440)
            fifo = os.fstat(write_fd)
        except BaseException:
            os.close(write_fd)
            raise
        gate = Gate(
            service,
            directory,
            uid,
            gid,
            (entry.st_dev, entry.st_ino),
            (fifo.st_dev, fifo.st_ino),
            write_fd,
        )
        self.gates[service] = gate
        return gate

    def _gate(self, service: str) -> Gate:
        gate = self.gates.get(service)
        if gate is None:
            raise ActivationError("activation_gate_unknown")
        directory = gate.path.lstat()
        if (
            not stat.S_ISDIR(directory.st_mode)
            or directory.st_uid != os.geteuid()
            or stat.S_IMODE(directory.st_mode) != 0o755
        ):
            raise ActivationError("activation_gate_changed")
        return gate

    def entered(self, service: str) -> bool:
        gate = self._gate(service)
        fd = os.open(gate.path / "entered", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or (info.st_dev, info.st_ino) != gate.entered_inode
                or info.st_uid != gate.uid
                or stat.S_IMODE(info.st_mode) != 0o600
            ):
                raise ActivationError("activation_gate_changed")
            raw = os.read(fd, 64)
            if raw not in (b"", (self.activation + "\n").encode()):
                raise ActivationError("activation_gate_changed")
            return bool(raw)
        finally:
            os.close(fd)

    def release(self, service: str, verify: Callable[[], None], deadline: float) -> None:
        """Verify while held, then release once. Uncertain writes must never be replayed."""
        if (
            not math.isfinite(deadline)
            or time.monotonic() >= deadline
            or service in self.released
            or service in self.closed
        ):
            raise ActivationError("activation_gate_deadline_or_replay")
        gate = self._gate(service)
        if not self.entered(service):
            raise ActivationError("activation_gate_not_entered")
        verify()
        self._gate(service)
        try:
            info = os.fstat(gate.write_fd)
            path_info = (gate.path / "release").lstat()
            if (
                not stat.S_ISFIFO(info.st_mode)
                or info.st_nlink != 1
                or (info.st_dev, info.st_ino) != gate.release_inode
                or (path_info.st_dev, path_info.st_ino) != gate.release_inode
                or info.st_uid != os.geteuid()
                or info.st_gid != gate.gid
                or stat.S_IMODE(info.st_mode) != 0o440
                or time.monotonic() >= deadline
            ):
                raise ActivationError("activation_gate_changed")
            self.released.add(service)  # retain uncertainty even if write/close reports failure
            line = (self.activation + "\n").encode()
            if os.write(gate.write_fd, line) != len(line):
                raise ActivationError("activation_gate_uncertain")
            # Retain the host descriptor until the shell consumes the whole line;
            # closing the last FIFO reader before the child opens it could drop data.
            while time.monotonic() < deadline:
                queued = struct.unpack(
                    "i", fcntl.ioctl(gate.write_fd, termios.FIONREAD, struct.pack("i", 0))
                )[0]
                if queued == 0:
                    self.close(service)
                    return
                time.sleep(min(0.01, max(0, deadline - time.monotonic())))
            raise ActivationError("activation_gate_uncertain")
        except OSError:
            raise ActivationError("activation_gate_uncertain") from None

    def close(self, service: str) -> None:
        gate = self._gate(service)
        if service in self.closed:
            return
        try:
            info = os.fstat(gate.write_fd)
            if (info.st_dev, info.st_ino) != gate.release_inode:
                raise ActivationError("activation_gate_fd_changed")
            self.closed.add(service)  # never retry close against a potentially recycled FD
            os.close(gate.write_fd)
        except OSError:
            raise ActivationError("activation_gate_uncertain") from None

    def close_all(self) -> None:
        failed = False
        for service in self.gates:
            try:
                self.close(service)
            except (OSError, ActivationError):
                failed = True
        if failed:
            raise ActivationError("activation_gate_uncertain")
