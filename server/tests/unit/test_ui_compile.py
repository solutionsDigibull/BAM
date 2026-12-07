"""The UI build client (`build/ui_compile.py`) and the `sbam-ui-builder` image's package list.

The job directory protocol is the sbam-toolchain's: files in, READY last, the container writes
`out/`, `result.json`, then DONE. A thread plays the container here; no Docker or Node is needed.
"""

import json
import threading
import time
from pathlib import Path

import pytest
import yaml
from sbam_workers.build.ui_compile import (
    DisabledCompiler,
    JobDirCompiler,
    UiCompileError,
    make_compiler,
)

ROOT = Path(__file__).resolve().parents[3]
FILES = {"index.html": b"<html/>", "package.json": b"{}", "vite.config.ts": b"export default {}"}


def container(
    jobs: Path, answer: dict[str, object], out: dict[str, bytes] | None = None
) -> threading.Thread:
    """A stand-in for the container: take the first READY job, write its answer, then DONE."""

    def work() -> None:
        for _ in range(200):
            ready = [j for j in jobs.iterdir() if (j / "READY").exists()] if jobs.is_dir() else []
            if ready:
                job = ready[0]
                for name, data in (out or {}).items():
                    (job / "out" / name).parent.mkdir(parents=True, exist_ok=True)
                    (job / "out" / name).write_bytes(data)
                (job / "result.json").write_text(json.dumps(answer))
                (job / "DONE").touch()
                return
            time.sleep(0.01)

    thread = threading.Thread(target=work)
    thread.start()
    return thread


def compiler(jobs: Path, timeout: float = 5.0) -> JobDirCompiler:
    return JobDirCompiler(jobs, timeout=timeout, poll=0.01)


def test_ui_build_t01_the_compiled_files_come_back_and_the_job_is_removed(tmp_path: Path) -> None:
    out = {"index.html": b"<html>built</html>", "assets/app.js": b"x"}
    thread = container(tmp_path, {"ok": True, "files": sorted(out)}, out)
    assert compiler(tmp_path).compile(FILES) == out
    thread.join()
    assert list(tmp_path.iterdir()) == []


def test_ui_build_t02_a_failed_build_says_why_with_the_log_tail(tmp_path: Path) -> None:
    thread = container(tmp_path, {"ok": False, "error": "tsc failed", "log": "error TS2304"})
    with pytest.raises(UiCompileError) as err:
        compiler(tmp_path).compile(FILES)
    thread.join()
    assert err.value.code == "BUILD_FAILED" and "TS2304" in err.value.log


def test_ui_build_t03_no_answer_in_time_is_a_timeout(tmp_path: Path) -> None:
    with pytest.raises(UiCompileError) as err:
        compiler(tmp_path, timeout=0.05).compile(FILES)
    assert err.value.code == "BUILD_TIMEOUT" and list(tmp_path.iterdir()) == []


def test_ui_build_t04_a_directory_that_is_not_mounted_is_never_invented(tmp_path: Path) -> None:
    with pytest.raises(UiCompileError) as err:
        compiler(tmp_path / "missing").compile(FILES)
    assert err.value.code == "JOBS_DIR_MISSING" and not (tmp_path / "missing").exists()


@pytest.mark.parametrize(
    "names, out",
    [
        (["index.html", "../escape.txt"], {"index.html": b"x"}),  # a name that leaves the output
        (["assets/app.js"], {"assets/app.js": b"x"}),  # no index.html
        ([], {}),  # nothing
    ],
)
def test_ui_build_t05_an_output_that_is_unsafe_or_incomplete_is_refused(
    tmp_path: Path, names: list[str], out: dict[str, bytes]
) -> None:
    thread = container(tmp_path, {"ok": True, "files": names}, out)
    with pytest.raises(UiCompileError) as err:
        compiler(tmp_path).compile(FILES)
    thread.join()
    assert err.value.code == "OUTPUT_INVALID"


def test_ui_build_t06_no_directory_means_nothing_is_compiled() -> None:
    assert isinstance(make_compiler("", 60), DisabledCompiler)
    with pytest.raises(UiCompileError) as err:
        make_compiler("", 60).compile(FILES)
    assert err.value.code == "COMPILER_DISABLED"
    assert isinstance(make_compiler("/ui-jobs", 60), JobDirCompiler)


def test_ui_build_t07_the_image_installs_exactly_the_templates_pinned_packages() -> None:
    template = yaml.safe_load(
        (ROOT / "server/templates/workflow-ui/1.0.0/template.yaml").read_text(encoding="utf-8")
    )
    image = json.loads(
        (ROOT / "compose/docker/ui-builder/package.json").read_text(encoding="utf-8")
    )
    assert image["dependencies"] == dict(sorted(template["dependencies"].items()))
    assert image["devDependencies"] == dict(sorted(template["dev_dependencies"].items()))
