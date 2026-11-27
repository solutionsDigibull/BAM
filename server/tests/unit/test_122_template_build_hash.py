"""#122: the CubeSandbox template's build hash (`scripts/sandbox_template_hash.py`).

The alias names the skill-runtime digest only, so a harness, base or Dockerfile change must change
this hash, the worker must carry the current value, and the host script must rebuild a template that
records another value or none.
"""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from sbam_workers.sandbox import template_build
from sbam_workers.sandbox.template_build import TEMPLATE_BUILD_HASH

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "sandbox_template_hash.py"
SHELL = ROOT / "scripts" / "sandbox-template.sh"
BASE = (
    "ghcr.io/tencentcloud/cubesandbox-base@sha256:"
    + "a1dd972a4eef85448f967daed3bda42c6be2b7f42bf64c1f4d38e63b3e935472"
)
OTHER_DIGEST = "sha256:" + "b" * 64

_spec = importlib.util.spec_from_file_location("sandbox_template_hash", SCRIPT)
assert _spec is not None and _spec.loader is not None
th: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(th)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """The inputs of the hash, copied: the Dockerfile, the harness directory and its closure."""
    root = tmp_path / "repo"
    for rel in [th.DOCKERFILE, *(f for f in th._stage_module(ROOT).listed())]:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, root / rel)
    shutil.copytree(
        ROOT / th.HARNESS,
        root / th.HARNESS,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return root


def edit(path: Path, text: str = "\n# changed\n") -> None:
    path.write_bytes(path.read_bytes() + text.encode())


def test_122_t01_the_workers_constant_is_the_current_build_hash() -> None:
    assert th.template_hash(ROOT) == TEMPLATE_BUILD_HASH, (
        "the template inputs changed: run `python scripts/sandbox_template_hash.py update` "
        "and rebuild the host's template with scripts/sandbox-template.sh"
    )


def test_122_t02_the_hash_is_deterministic_and_location_independent(tree: Path) -> None:
    first = th.template_hash(tree)
    assert first == th.template_hash(tree) == th.template_hash(ROOT)
    assert first.startswith("sha256:") and len(first) == 71


@pytest.mark.parametrize(
    "rel",
    [
        "compose/sandbox-runner/harness/run_cases.py",
        "compose/sandbox-runner/harness/child_server.py",
        "compose/sandbox-runner/harness/vendored_canonical.py",  # a stand-in
        "server/contracts/sbam_contracts/sandbox.py",  # in the files.txt closure
        "server/workers/sbam_workers/test/harness.py",
    ],
)
def test_122_t03_a_harness_file_change_changes_the_hash(tree: Path, rel: str) -> None:
    before = th.template_hash(tree)
    edit(tree / rel)
    assert th.template_hash(tree) != before


def test_122_t04_a_file_list_change_changes_the_hash(tree: Path) -> None:
    before = th.template_hash(tree)
    files = tree / th.HARNESS / "files.txt"
    files.write_text(
        files.read_text().replace("server/workers/sbam_workers/test/harness.py\n", ""),
        newline="\n",
    )
    assert th.template_hash(tree) != before


def test_122_t05_files_outside_the_staged_harness_do_not_change_it(tree: Path) -> None:
    before = th.template_hash(tree)
    extra = tree / "server/workers/sbam_workers/sandbox/unrelated.py"
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text("x = 1\n")
    edit(tree / th.HARNESS / "files.txt", "# a comment only\n")
    assert th.template_hash(tree) == before


def test_122_t06_a_dockerfile_change_changes_the_hash(tree: Path) -> None:
    before = th.template_hash(tree)
    edit(tree / th.DOCKERFILE, "RUN true\n")
    assert th.template_hash(tree) != before


def test_122_t07_the_base_pin_is_part_of_the_hash(tree: Path) -> None:
    before = th.template_hash(tree)
    assert th.default_base(tree) == BASE
    # the same digest from a mirror is the same template
    assert th.template_hash(tree, "mirror.local/cube-base@" + BASE.split("@")[1]) == before
    # another digest, or an unpinned tag, is another template
    assert th.template_hash(tree, "ghcr.io/tencentcloud/cubesandbox-base@" + OTHER_DIGEST) != before
    assert th.template_hash(tree, "ghcr.io/tencentcloud/cubesandbox-base:latest") != before
    dockerfile = tree / th.DOCKERFILE
    dockerfile.write_text(
        dockerfile.read_text().replace(BASE.split("@")[1], OTHER_DIGEST), newline="\n"
    )
    assert th.template_hash(tree) != before


def test_122_t08_crlf_checkouts_hash_like_the_linux_host(tree: Path) -> None:
    before = th.template_hash(tree)
    for path in (tree / th.HARNESS / "run_cases.py", tree / th.DOCKERFILE):
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert th.template_hash(tree) == before


def test_122_t09_the_constant_is_not_part_of_what_it_hashes() -> None:
    listed = th._stage_module(ROOT).listed()
    assert "server/workers/sbam_workers/sandbox/template_build.py" not in listed
    assert template_build.__file__ is not None


@pytest.mark.parametrize(
    ("ready", "recorded", "force", "expected"),
    [
        (True, TEMPLATE_BUILD_HASH, False, "keep"),
        (True, TEMPLATE_BUILD_HASH + "\n", False, "keep"),
        (True, TEMPLATE_BUILD_HASH, True, "build: --force"),
        (False, TEMPLATE_BUILD_HASH, False, "build: no READY template has the alias"),
        (
            True,
            "",
            False,
            "build: the template records no build hash (built before #122)",
        ),
        (
            True,
            "<no value>",
            False,
            "build: the template records no build hash (built before #122)",
        ),
        (
            True,
            OTHER_DIGEST,
            False,
            "build: the template was built from another harness, Dockerfile or base",
        ),
    ],
)
def test_122_t10_the_host_script_rebuilds_anything_but_a_current_ready_template(
    ready: bool, recorded: str, force: bool, expected: str
) -> None:
    assert (
        th.decide(ready=ready, recorded=recorded, want=TEMPLATE_BUILD_HASH, force=force) == expected
    )


def test_122_t11_the_cli_answers_what_the_shell_script_reads() -> None:
    def cli(*args: str) -> str:
        done = subprocess.run(  # noqa: S603 - fixed argv
            [sys.executable, "-I", str(SCRIPT), *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    assert cli("hash") == TEMPLATE_BUILD_HASH
    assert (
        cli(
            "decide",
            "--want",
            TEMPLATE_BUILD_HASH,
            "--recorded",
            TEMPLATE_BUILD_HASH,
            "--ready",
            "1",
        )
        == "keep"
    )
    assert cli(
        "decide", "--want", TEMPLATE_BUILD_HASH, "--recorded", "", "--ready", "1"
    ).startswith("build:")


def test_122_t12_the_shell_script_bakes_the_hash_and_asks_the_helper() -> None:
    text = SHELL.read_text()
    assert "sandbox_template_hash.py" in text
    assert (
        "TEMPLATE_HASH=$WANT" in text
    )  # the build arg the Dockerfile writes to /etc/sbam-template
    assert "org.sbam.template-hash" in text  # where the recorded hash is read back
    dockerfile = (ROOT / th.DOCKERFILE).read_text()
    assert "/etc/sbam-template" in dockerfile and "org.sbam.template-hash" in dockerfile


def test_122_t13_update_rewrites_the_constant_to_the_current_hash(tree: Path) -> None:
    constant = tree / th.CONSTANT_FILE
    constant.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / th.CONSTANT_FILE, constant)
    edit(tree / th.HARNESS / "run_cases.py")
    value = th.update_constant(tree)
    assert value == th.template_hash(tree) != TEMPLATE_BUILD_HASH
    assert f'"{value}"' in constant.read_text()
    assert th.update_constant(tree) == value  # idempotent
