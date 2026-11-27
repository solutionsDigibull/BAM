"""The CubeSandbox template's build hash, and whether a host's template is stale (#122, ADR 0023).

    python3 -I scripts/sandbox_template_hash.py hash [--base-image REF]
    python3 -I scripts/sandbox_template_hash.py decide --want H --recorded R --ready 0|1 --force 0|1
    python3 -I scripts/sandbox_template_hash.py update        # rewrite the worker's constant

The alias `sbam-rt-<56 hex>` names the skill-runtime digest only. What else goes into a template is
hashed here, so a change to any of it is a different template even when the runtime is the same:

  * `compose/docker/sandbox-template.Dockerfile`, byte for byte (it carries the pinned base digest
    and every step that lays out /opt/sbam, /etc and /work);
  * the base image the build really used: the `@sha256:` digest of `--base-image` (or of the
    Dockerfile's `CUBE_BASE_IMAGE` default), so a mirror of the same digest is the same template;
  * the staged in-VM harness, exactly as `stage.py` lays out /opt/sbam/harness (files.txt closure,
    stand-ins, run_cases.py, child_server.py): every path and every byte.

The value is `sha256:<64 hex>`. `sandbox-template.sh` bakes it into the template
(`/etc/sbam-template` and the image label `org.sbam.template-hash`), and the worker compares the
VM's file with `TEMPLATE_BUILD_HASH` in server/workers/sbam_workers/sandbox/template_build.py on
every run; a unit test fails when that constant is not this script's answer. Line endings are
normalised to LF, so a Windows checkout and the Linux host agree. Only the standard library: the
host needs `python3` only.
"""

import argparse
import hashlib
import importlib.util
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = "compose/docker/sandbox-template.Dockerfile"
HARNESS = "compose/sandbox-runner/harness"
CONSTANT_FILE = "server/workers/sbam_workers/sandbox/template_build.py"
VERSION = b"sbam-template-build v1\n"
_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_BASE_ARG = re.compile(r"^ARG CUBE_BASE_IMAGE=(\S+)\s*$", re.M)
_CONSTANT = re.compile(r'^(TEMPLATE_BUILD_HASH: Final = \(\s*)"[^"]*"', re.M)


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _part(h: "hashlib._Hash", name: str, data: bytes) -> None:
    """A length-prefixed field: no two different inputs can produce the same byte stream."""
    key = name.encode("utf-8")
    h.update(b"%d:%s%d:" % (len(key), key, len(data)))
    h.update(data)


def default_base(root: Path = ROOT) -> str:
    match = _BASE_ARG.search((root / DOCKERFILE).read_text("utf-8"))
    if match is None:
        raise SystemExit(f"{DOCKERFILE}: no `ARG CUBE_BASE_IMAGE=<ref>` default")
    return match.group(1)


def base_identity(ref: str) -> str:
    """The pinned digest of a base reference (`name@sha256:<hex>`), else the reference itself, so
    an unpinned base is a template of its own and the worker refuses it."""
    _, at, digest = ref.partition("@")
    return digest if at and _HASH.fullmatch(digest) else ref


def _stage_module(root: Path) -> object:
    spec = importlib.util.spec_from_file_location(
        "sbam_stage_for_hash", root / HARNESS / "stage.py"
    )
    if spec is None or spec.loader is None:
        raise SystemExit(f"{HARNESS}/stage.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def staged_harness(root: Path = ROOT) -> dict[str, bytes]:
    """/opt/sbam/harness as the template build lays it out: relative POSIX path -> bytes."""
    stage = _stage_module(root)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        stage.stage(root, out)  # type: ignore[attr-defined]
        return {
            path.relative_to(out).as_posix(): path.read_bytes()
            for path in sorted(out.rglob("*"))
            if path.is_file()
        }


def template_hash(root: Path = ROOT, base_image: str | None = None) -> str:
    h = hashlib.sha256(VERSION)
    _part(h, "dockerfile", _lf((root / DOCKERFILE).read_bytes()))
    _part(h, "base", base_identity(base_image or default_base(root)).encode("utf-8"))
    for path, data in sorted(staged_harness(root).items()):
        _part(h, "harness/" + path, _lf(data))
    return "sha256:" + h.hexdigest()


def decide(*, ready: bool, recorded: str, want: str, force: bool) -> str:
    """`keep`, or `build: <why>`. Anything but a READY template that records exactly `want` is
    rebuilt; a template from before the build hash (no label) is stale."""
    if force:
        return "build: --force"
    if not ready:
        return "build: no READY template has the alias"
    recorded = recorded.strip()
    if not _HASH.fullmatch(recorded):
        return "build: the template records no build hash (built before #122)"
    if recorded != want:
        return "build: the template was built from another harness, Dockerfile or base"
    return "keep"


def update_constant(root: Path = ROOT) -> str:
    path = root / CONSTANT_FILE
    text = path.read_text("utf-8")
    value = template_hash(root)
    new, count = _CONSTANT.subn(rf'\g<1>"{value}"', text)
    if count != 1:
        raise SystemExit(f'{CONSTANT_FILE}: no single `TEMPLATE_BUILD_HASH: Final = ("...")`')
    if new != text:
        path.write_text(new, "utf-8", newline="\n")
    return value


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    cmd_hash = sub.add_parser("hash", help="print the build hash")
    cmd_hash.add_argument("--base-image", default=None)
    cmd_decide = sub.add_parser("decide", help="print `keep` or `build: <why>`")
    cmd_decide.add_argument("--want", required=True)
    cmd_decide.add_argument("--recorded", default="")
    cmd_decide.add_argument("--ready", choices=("0", "1"), required=True)
    cmd_decide.add_argument("--force", choices=("0", "1"), default="0")
    sub.add_parser("update", help=f"rewrite TEMPLATE_BUILD_HASH in {CONSTANT_FILE}")
    args = parser.parse_args(argv)
    if args.command == "hash":
        print(template_hash(base_image=args.base_image))
    elif args.command == "decide":
        if not _HASH.fullmatch(args.want):
            parser.error("--want must be sha256:<64 hex>")
        print(
            decide(
                ready=args.ready == "1",
                recorded=args.recorded,
                want=args.want,
                force=args.force == "1",
            )
        )
    else:
        print(update_constant())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
