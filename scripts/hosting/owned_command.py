"""Linux owned-child execution with bounded capture; never a Docker cancellation proof."""

import math
import os
import selectors
import signal
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class CommandError(Exception):
    """Only fixed diagnostic codes; cleanup uncertainty must retain adapter ownership."""

    def __init__(self, code: str, *, cleanup_complete: bool, resources_closed: bool = True) -> None:
        super().__init__(code)
        self.cleanup_complete = cleanup_complete
        self.resources_closed = resources_closed
        self.containment_verified = False


@dataclass(frozen=True)
class CommandResult:
    stdout: bytes
    stderr: bytes
    containment_verified: bool = False


def _cleanup(child: subprocess.Popen[bytes], deadline: float) -> bool:
    # The leader is deliberately not reaped until group signalling completes: its PID
    # cannot be recycled as an unrelated process group while this owner signals it.
    try:
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if os.getpgid(child.pid) != child.pid:
            return False
    except (OSError, ChildProcessError):
        return False
    try:
        os.killpg(child.pid, signal.SIGTERM)
        try:
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        finally:
            # Escalation still runs if the grace period itself is interrupted.
            os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        return False
    try:
        child.wait(timeout=max(0, deadline - time.monotonic()))
        while time.monotonic() < deadline:
            try:
                os.killpg(child.pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(min(0.01, max(0, deadline - time.monotonic())))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return False


def run_command(
    argv: tuple[str, ...],
    *,
    env: Mapping[str, str],
    cwd: Path,
    deadline: float,
    cleanup_deadline: float,
    output_limit: int = 1024 * 1024,
) -> CommandResult:
    """Run once with an explicit environment and an absolute work/cleanup deadline.

    Caller reserves cleanup within its own total budget. Only the owned Linux process
    group is signalled; escaped descendants or daemon-created work need separate fencing.
    Captured success output is private caller data and must never be logged implicitly.
    """
    now = time.monotonic()
    if (
        not isinstance(argv, tuple)
        or not argv
        or len(argv) > 256
        or any(not isinstance(arg, str) or "\x00" in arg or len(arg) > 4096 for arg in argv)
        or not argv[0].startswith("/")
        or not isinstance(cwd, Path)
        or not cwd.is_absolute()
        or str(cwd).startswith("//")
        or ".." in cwd.parts
        or not math.isfinite(now)
        or not isinstance(env, Mapping)
        or len(env) > 256
        or any(
            not isinstance(key, str)
            or not key
            or "=" in key
            or "\x00" in key
            or not isinstance(value, str)
            or "\x00" in value
            or len(key) + len(value) > 16384
            for key, value in env.items()
        )
        or any(
            type(value) not in (int, float) or (type(value) is float and not math.isfinite(value))
            for value in (deadline, cleanup_deadline)
        )
        or not now < deadline < cleanup_deadline <= now + 600
        or type(output_limit) is not int
        or not 1 <= output_limit <= 1024 * 1024
    ):
        raise CommandError("command_invalid_input", cleanup_complete=True)
    child: subprocess.Popen[bytes] | None = None
    selector = selectors.DefaultSelector()
    captured = {"stdout": bytearray(), "stderr": bytearray()}
    code = "command_failed"
    exited = False
    try:
        child = subprocess.Popen(
            argv,
            env=dict(env),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
            shell=False,
        )
        for name, stream in (("stdout", child.stdout), ("stderr", child.stderr)):
            if stream is None:
                raise RuntimeError()
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, name)
        total = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                code = "command_deadline"
                break
            # WNOWAIT observes completion without releasing leader PID ownership.
            status = os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            if not selector.get_map() and status is not None:
                exited = status.si_code == os.CLD_EXITED and status.si_status == 0
                code = "command_exit"
                break
            for key, _ in selector.select(min(remaining, 0.05)):
                data = os.read(key.fd, min(65536, output_limit - total + 1))
                if not data:
                    selector.unregister(key.fileobj)
                    continue
                total += len(data)
                if total > output_limit:
                    code = "command_output_limit"
                    raise OverflowError()
                captured[key.data].extend(data)
    except (KeyboardInterrupt, SystemExit):
        code = "command_interrupted"
    except OverflowError:
        code = "command_output_limit"
    except Exception:  # noqa: BLE001 - arguments/output/OS errors must stay private
        code = "command_failed"
    finally:
        cleaned = child is None
        if child is not None:
            try:
                cleaned = _cleanup(child, cleanup_deadline)
            except BaseException:  # noqa: BLE001 - even interrupted cleanup is uncertain
                cleaned = False
        resources_closed = True
        for resource in (
            (selector, child.stdout, child.stderr) if child is not None else (selector,)
        ):
            if resource is not None:
                try:
                    resource.close()
                except BaseException:  # noqa: BLE001 - attempt every close; fixed diagnostics only
                    resources_closed = False
    if not cleaned:
        raise CommandError(
            code, cleanup_complete=False, resources_closed=resources_closed
        ) from None
    if not resources_closed:
        raise CommandError(
            "command_resource_close" if exited else code,
            cleanup_complete=True,
            resources_closed=False,
        ) from None
    if not exited or time.monotonic() >= cleanup_deadline:
        raise CommandError(code, cleanup_complete=True) from None
    return CommandResult(bytes(captured["stdout"]), bytes(captured["stderr"]))
