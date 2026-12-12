"""Compile a Workflow's UI bundle (the `sbam-ui-builder` container), never inside a worker.

The certified bundle is source: a React + Vite + TypeScript project the drift gate checks file by
file (ADR 0033). A browser cannot run it (`index.html` loads `/src/main.tsx`), so Staging has
nothing to show unless something compiles it. This is that step's port, like `gates/toolchain.py`
for the static tools:

* `JobDirCompiler` hands the source files to the `sbam-ui-builder` container through a shared job
  directory and reads back the compiled files. The container has no network, and the template's
  pinned packages are installed in its image, so a build needs nothing from outside and nothing in
  the bundle is installed or run at build time except `tsc` and `vite build`.
* Tests use a fake that implements the same protocol.

A compile that cannot run (no directory, no container, a TypeScript error) raises `UiCompileError`;
the stage records it and goes on, so a deployment without the container builds everything else as
before.
"""

import json
import shutil
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final, Protocol

MAX_OUT_BYTES: Final = 40 * 1024 * 1024
MAX_OUT_FILES: Final = 500
TOOL: Final = "vite-build"


class UiCompileError(Exception):
    """The bundle could not be compiled; `code` is stable, `log` is the tail of the build output."""

    def __init__(self, code: str, message: str, log: str = "") -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.log = log[-2000:]


class UiCompiler(Protocol):
    name: str

    def compile(self, files: Mapping[str, bytes]) -> dict[str, bytes]: ...


class DisabledCompiler:
    name = "none"

    def compile(self, files: Mapping[str, bytes]) -> dict[str, bytes]:
        raise UiCompileError("COMPILER_DISABLED", "no UI build container is configured")


class JobDirCompiler:
    """Jobs for the `sbam-ui-builder` container, through the shared `jobs_dir`."""

    name = "ui-builder"

    def __init__(
        self,
        jobs_dir: Path,
        timeout: float = 300.0,
        poll: float = 0.25,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.jobs_dir, self.timeout, self.poll = jobs_dir, timeout, poll
        self.clock, self.sleep = clock, sleep

    def compile(self, files: Mapping[str, bytes]) -> dict[str, bytes]:
        if (
            not self.jobs_dir.is_dir()
        ):  # not mounted: never invent it and wait for a runner that cannot see it
            raise UiCompileError("JOBS_DIR_MISSING", "the UI build jobs directory is not mounted")
        job = self.jobs_dir / uuid.uuid4().hex
        try:
            job.mkdir()
            for name, data in files.items():
                target = job / "files" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            (job / "request.json").write_text(json.dumps({"tool": TOOL}))
            (job / "READY").touch()  # last: the runner takes a job only once it is complete
            deadline = self.clock() + self.timeout
            while not (job / "DONE").exists():
                if self.clock() > deadline:
                    raise UiCompileError("BUILD_TIMEOUT", "the UI builder did not answer in time")
                self.sleep(self.poll)
            result = json.loads((job / "result.json").read_text(encoding="utf-8"))
            if not result.get("ok"):
                raise UiCompileError(
                    "BUILD_FAILED",
                    str(result.get("error") or "the build failed")[:200],
                    str(result.get("log", "")),
                )
            return self._read(job, result.get("files"))
        except OSError as exc:
            raise UiCompileError(
                "JOBS_DIR_FAILED", f"the jobs directory failed: {type(exc).__name__}"
            ) from None
        except ValueError:
            raise UiCompileError(
                "RESULT_UNREADABLE", "the UI builder answered with something unreadable"
            ) from None
        finally:
            shutil.rmtree(job, ignore_errors=True)

    @staticmethod
    def _read(job: Path, names: object) -> dict[str, bytes]:
        if not isinstance(names, list) or not names or len(names) > MAX_OUT_FILES:
            raise UiCompileError("OUTPUT_INVALID", "the build output is empty or too large")
        out: dict[str, bytes] = {}
        total = 0
        root = (job / "out").resolve()
        for name in names:
            if not isinstance(name, str):
                raise UiCompileError("OUTPUT_INVALID", "a file name is not text")
            # `.resolve()` already follows a symlink to its real target, so `path` here is never
            # itself a symlink; `root not in path.parents` is what actually keeps a symlink (or
            # `..`) from escaping the job's own output.
            path = (root / name).resolve()
            if root not in path.parents:
                raise UiCompileError("OUTPUT_INVALID", "a file is outside the build output")
            data = path.read_bytes()
            total += len(data)
            if total > MAX_OUT_BYTES:
                raise UiCompileError("OUTPUT_INVALID", "the build output is too large")
            out[name] = data
        if "index.html" not in out:
            raise UiCompileError("OUTPUT_INVALID", "the build output has no index.html")
        return out


def make_compiler(jobs_dir: str, timeout: float) -> UiCompiler:
    """The compiler the worker settings name; no directory means nothing is compiled."""
    if jobs_dir:
        return JobDirCompiler(Path(jobs_dir), timeout)
    return DisabledCompiler()
