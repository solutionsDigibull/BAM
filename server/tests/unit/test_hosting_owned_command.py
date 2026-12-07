"""EXEC-T01..T04: synthetic Linux children only; no Docker, network or credentials."""

import importlib
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
command = importlib.import_module("owned_command")


def run(source: str, *, timeout: float = 3, **kwargs: Any) -> Any:
    now = time.monotonic()
    return command.run_command(
        (sys.executable, "-c", source),
        env={"SYNTHETIC_ONLY": "yes"},
        cwd=kwargs.pop("cwd", Path("/")),
        deadline=now + timeout,
        cleanup_deadline=now + timeout + 1,
        **kwargs,
    )


def test_exec_t01_explicit_environment_and_capture() -> None:
    result = run(
        "import os,sys; assert dict(os.environ).get('SYNTHETIC_ONLY')=='yes'; "
        "assert 'HOME' not in os.environ; print('out'); print('err',file=sys.stderr)"
    )
    assert result.stdout == b"out\n"
    assert result.stderr == b"err\n"
    assert result.containment_verified is False


def test_exec_t01_explicit_cwd(tmp_path: Path) -> None:
    result = run("import os; print(os.getcwd())", cwd=tmp_path)
    assert result.stdout.decode().strip() == str(tmp_path)


def test_exec_t01_nonzero_redacted() -> None:
    with pytest.raises(command.CommandError, match=r"^command_exit$") as error:
        run("import sys; print('synthetic-private'); sys.exit(7)")
    assert error.value.cleanup_complete
    assert "synthetic-private" not in str(error.value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("deadline", float("nan")),
        ("deadline", float("inf")),
        ("deadline", -1),
        ("cleanup_deadline", float("nan")),
        ("output_limit", 0),
        ("cwd", Path("relative")),
    ],
)
def test_exec_t01_bad_budget(field: str, value: Any) -> None:
    params = dict(
        env={}, cwd=Path("/"), deadline=time.monotonic() + 1, cleanup_deadline=time.monotonic() + 2
    )
    params[field] = value
    with pytest.raises(command.CommandError, match=r"^command_invalid_input$"):
        command.run_command((sys.executable, "-c", "pass"), **params)


def test_exec_t01_spawn_failure_redacted() -> None:
    now = time.monotonic()
    with pytest.raises(command.CommandError, match=r"^command_failed$") as error:
        command.run_command(
            ("/nonexistent/synthetic-private",),
            env={},
            cwd=Path("/"),
            deadline=now + 1,
            cleanup_deadline=now + 2,
        )
    assert error.value.cleanup_complete


def test_exec_t02_timeout_reaped() -> None:
    start = time.monotonic()
    with pytest.raises(command.CommandError, match=r"^command_deadline$") as error:
        run("import time; time.sleep(30)", timeout=0.15)
    assert error.value.cleanup_complete
    assert time.monotonic() - start < 2


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_exec_t02_capture_overflow(stream: str) -> None:
    with pytest.raises(command.CommandError, match=r"^command_output_limit$") as error:
        run(f"import sys; sys.{stream}.write('x'*1000000)", output_limit=256)
    assert error.value.cleanup_complete


def test_exec_t03_detached_group_and_no_stdin() -> None:
    result = run(
        "import os,sys; assert os.getpid()==os.getpgrp()==os.getsid(0); "
        "assert sys.stdin.read()==''; print('isolated')"
    )
    assert result.stdout == b"isolated\n"


def test_exec_t03_descendant_does_not_keep_command_alive(tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    source = (
        "import subprocess,sys,time,pathlib; "
        "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']); "
        f"pathlib.Path({str(pidfile)!r}).write_text(str(child.pid)); time.sleep(30)"
    )
    with pytest.raises(command.CommandError, match=r"^command_deadline$"):
        run(source, timeout=0.3)
    pid = int(pidfile.read_text())
    stat = Path(f"/proc/{pid}/stat")
    # Orphan zombies cannot be reaped by this process. Uncertain group cleanup must
    # stay explicit; a surviving runnable descendant would violate cancellation.
    if stat.exists():
        assert stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


def test_exec_t03_parent_exit_first_pipes_held(tmp_path: Path) -> None:
    pidfile = tmp_path / "orphan.pid"
    source = (
        "import subprocess,sys,pathlib; "
        "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']); "
        f"pathlib.Path({str(pidfile)!r}).write_text(str(child.pid))"
    )
    with pytest.raises(command.CommandError, match=r"^command_deadline$") as error:
        run(source, timeout=0.3)
    assert error.value.containment_verified is False
    stat = Path(f"/proc/{int(pidfile.read_text())}/stat")
    if stat.exists():
        assert stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


def test_exec_t02_dual_stream_flood() -> None:
    with pytest.raises(command.CommandError, match=r"^command_output_limit$") as error:
        run(
            "import os; " "[(os.write(1,b'x'*4096),os.write(2,b'y'*4096)) for _ in range(10000)]",
            output_limit=8192,
        )
    assert error.value.cleanup_complete


def test_exec_t04_interruption_cleans_owned_child(monkeypatch: pytest.MonkeyPatch) -> None:
    waitid = os.waitid
    interrupted = False

    def interrupt(*args: Any) -> Any:
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            raise KeyboardInterrupt()
        return waitid(*args)

    monkeypatch.setattr(os, "waitid", interrupt)
    with pytest.raises(command.CommandError, match=r"^command_interrupted$") as error:
        run("import time; time.sleep(30)")
    assert error.value.cleanup_complete


def test_exec_t04_uncertain_cleanup_not_success(monkeypatch: pytest.MonkeyPatch) -> None:
    cleanup = command._cleanup

    def uncertain(child: Any, deadline: float) -> bool:
        assert cleanup(child, deadline)
        return False

    monkeypatch.setattr(command, "_cleanup", uncertain)
    with pytest.raises(command.CommandError) as error:
        run("pass")
    assert error.value.cleanup_complete is False


def test_exec_t04_cleanup_failure_preserves_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    cleanup = command._cleanup

    def fail_after_cleanup(child: Any, deadline: float) -> bool:
        assert cleanup(child, deadline)
        raise OSError("synthetic-private")

    monkeypatch.setattr(command, "_cleanup", fail_after_cleanup)
    with pytest.raises(command.CommandError, match=r"^command_deadline$") as error:
        run("import time;time.sleep(30)", timeout=0.15)
    assert error.value.cleanup_complete is False


def test_exec_t04_missing_child_ownership_never_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*args: Any) -> None:
        raise ChildProcessError()

    def forbidden(*args: Any) -> None:
        pytest.fail("must not signal without owned child identity")

    monkeypatch.setattr(os, "waitid", missing)
    monkeypatch.setattr(os, "killpg", forbidden)
    assert not command._cleanup(SimpleNamespace(pid=123), time.monotonic() + 1)


@pytest.mark.parametrize("failing", ["selector", "stdout", "stderr", "all"])
@pytest.mark.parametrize("initial", ["success", "deadline", "interrupted"])
def test_exec_t04_close_faults_are_structured(
    monkeypatch: pytest.MonkeyPatch, failing: str, initial: str
) -> None:
    closed: list[str] = []
    selector_type = command.selectors.DefaultSelector
    selector_close = selector_type.close
    popen = command.subprocess.Popen

    def selector_fault(self: Any) -> None:
        selector_close(self)
        closed.append("selector")
        if failing in {"selector", "all"}:
            raise OSError("synthetic-private-cleanup-detail")

    class Stream:
        def __init__(self, wrapped: Any, name: str) -> None:
            self.wrapped = wrapped
            self.name = name

        def fileno(self) -> int:
            return int(self.wrapped.fileno())

        def close(self) -> None:
            self.wrapped.close()
            closed.append(self.name)
            if failing in {self.name, "all"}:
                raise OSError("synthetic-private-cleanup-detail")

    def spawn(*args: Any, **kwargs: Any) -> Any:
        child = popen(*args, **kwargs)
        child.stdout = Stream(child.stdout, "stdout")
        child.stderr = Stream(child.stderr, "stderr")
        return child

    monkeypatch.setattr(selector_type, "close", selector_fault)
    monkeypatch.setattr(command.subprocess, "Popen", spawn)
    if initial == "interrupted":
        waitid = os.waitid
        fired = False

        def interrupt(*args: Any) -> Any:
            nonlocal fired
            if not fired:
                fired = True
                raise KeyboardInterrupt()
            return waitid(*args)

        monkeypatch.setattr(os, "waitid", interrupt)
    expected = {
        "success": "command_resource_close",
        "deadline": "command_deadline",
        "interrupted": "command_interrupted",
    }[initial]
    with pytest.raises(command.CommandError, match=f"^{expected}$") as error:
        run("pass" if initial == "success" else "import time;time.sleep(30)", timeout=0.15)
    assert error.value.cleanup_complete is True
    assert error.value.resources_closed is False
    assert "synthetic-private" not in str(error.value)
    assert closed == ["selector", "stdout", "stderr"]
