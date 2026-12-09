"""#1348: synthetic staging faults; no real vault, host mount or credentials."""

import importlib.util
import os
import stat
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts/hosting"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location(
    "openbao_publication", SCRIPTS / "sbam-sync-secrets.py"
)
assert SPEC and SPEC.loader
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)


def bundle(version: int = 1) -> Any:
    return publisher.Bundle(version, {"db_password": "synthetic-only"}, "PORTAL='fixture.test'\n")


@pytest.mark.parametrize(
    "uid,mode,size,credential,valid",
    [
        (0, 0o400, 8, True, True),
        (0, 0o644, 8, False, True),
        (0, 0o440, 8, True, False),
        (1, 0o400, 8, True, False),
        (0, 0o400, 65537, True, False),
        (0, 0o666, 8, False, False),
    ],
)
def test_vault_t04_private_input_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    uid: int,
    mode: int,
    size: int,
    credential: bool,
    valid: bool,
) -> None:
    path = tmp_path / "input"
    path.write_text("synthetic")
    monkeypatch.setattr(
        publisher.os,
        "fstat",
        lambda _: SimpleNamespace(st_uid=uid, st_mode=stat.S_IFREG | mode, st_size=size),
    )
    if valid:
        assert publisher.private_file(path, credential=credential) == "synthetic"
    else:
        with pytest.raises(publisher.DeliveryError):
            publisher.private_file(path, credential=credential)


@pytest.mark.parametrize("kind", ["symlink", "fifo", "directory"])
def test_vault_t04_nonregular_credentials_fail_without_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    path = tmp_path / "input"
    if kind == "symlink":
        path.symlink_to(tmp_path / "missing")
    elif kind == "fifo":
        os.mkfifo(path)
    else:
        path.mkdir()
    original_open = os.open

    def nonblocking(name: Any, flags: int) -> int:
        assert flags & os.O_NONBLOCK and flags & os.O_NOFOLLOW
        return original_open(name, flags)

    monkeypatch.setattr(publisher.os, "open", nonblocking)
    with pytest.raises(publisher.DeliveryError):
        publisher.private_file(path, credential=True)


def test_vault_t04_opened_credentials_remain_pinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, other = tmp_path / "input", tmp_path / "other"
    path.write_text("original")
    path.chmod(0o400)
    other.write_text("replacement")
    opened, inspected = os.open, os.fstat

    def replace_after_open(name: Any, flags: int) -> int:
        fd = opened(name, flags)
        path.rename(tmp_path / "old")
        path.symlink_to(other)
        return fd

    def inspect_fd(fd: int) -> Any:
        info = inspected(fd)
        return SimpleNamespace(st_uid=0, st_mode=info.st_mode, st_size=info.st_size)

    monkeypatch.setattr(publisher.os, "open", replace_after_open)
    monkeypatch.setattr(publisher.os, "fstat", inspect_fd)
    assert publisher.private_file(path, credential=True) == "original"


def mountinfo(
    root: Path, options: str = "rw,noswap,nodev,nosuid,noexec", device: str | None = None
) -> str:
    device = device or f"{os.major(root.stat().st_dev)}:{os.minor(root.stat().st_dev)}"
    return f"40 20 {device} / {root} {options} - tmpfs tmpfs rw,size=16384k,noswap\n"


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "host-hidden",
        "wrong-device",
        "disk",
        "swappable",
        "executable",
        "unbounded",
        "wrong-owner",
        "wrong-mode",
        "duplicate",
    ],
)
def test_vault_t04_t07_host_visible_protected_mount(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    actual = Path.lstat
    info = tmp_path.lstat()
    root_info = SimpleNamespace(
        st_uid=1 if fault == "wrong-owner" else 0,
        st_gid=0,
        st_mode=stat.S_IFDIR | (0o755 if fault == "wrong-mode" else 0o700),
        st_dev=info.st_dev,
    )
    monkeypatch.setattr(Path, "lstat", lambda path: root_info if path == tmp_path else actual(path))
    monkeypatch.setattr(
        publisher.os,
        "statvfs",
        lambda _: SimpleNamespace(f_blocks=8192 if fault == "unbounded" else 4096, f_frsize=4096),
    )
    local = mountinfo(tmp_path)
    host = (
        ""
        if fault == "host-hidden"
        else mountinfo(tmp_path, device="0:123")
        if fault == "wrong-device"
        else local
    )
    if fault == "disk":
        local = local.replace("- tmpfs", "- ext4")
    if fault == "swappable":
        local = local.replace(",noswap", "")
    if fault == "executable":
        local = local.replace(",noexec", "")
    if fault == "duplicate":
        local *= 2
    if fault == "none":
        publisher.protected_mount(tmp_path, local, host)
    else:
        with pytest.raises(publisher.DeliveryError):
            publisher.protected_mount(tmp_path, local, host)


@pytest.fixture
def ownership(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    requested: list[tuple[int, int]] = []
    monkeypatch.setattr(publisher.os, "fchown", lambda _, uid, gid: requested.append((uid, gid)))
    return requested


def test_vault_t07_t09_pinned_generations_and_permissions(
    tmp_path: Path,
    ownership: list[tuple[int, int]],
) -> None:
    with publisher.activation_lock(tmp_path):
        first = publisher.stage(bundle(), tmp_path)
    with publisher.activation_lock(tmp_path):
        second = publisher.stage(bundle(2), tmp_path)
    assert first != second and (tmp_path / "current").resolve() == second
    for path in (first, second):
        assert (path / "db_password").read_text() == "synthetic-only"
        assert (path / ".compose.env").read_text() == "PORTAL='fixture.test'\n"
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
        assert stat.S_IMODE((path / "db_password").stat().st_mode) == 0o440
        assert stat.S_IMODE((path / ".compose.env").stat().st_mode) == 0o400
    assert ownership == [(0, 41000), (0, 0)] * 2
    assert not (tmp_path / "ready").exists()


def test_vault_t07_permissions_survive_restrictive_umask(
    tmp_path: Path,
    ownership: list[tuple[int, int]],
) -> None:
    previous = os.umask(0o777)
    try:
        generation = publisher.stage(bundle(), tmp_path)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(generation.stat().st_mode) == 0o700
    assert (generation / "db_password").read_text() == "synthetic-only"


@pytest.mark.parametrize("fault", ["before-rename", "after-rename", "uncertain-target", "write"])
def test_vault_t06_publication_faults_never_remove_live_generation(
    tmp_path: Path,
    ownership: list[tuple[int, int]],
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    previous = publisher.stage(bundle(), tmp_path)
    replace, readlink = Path.replace, os.readlink
    renamed = False

    def fail_replace(link: Path, destination: Path) -> Path:
        nonlocal renamed
        if fault == "before-rename":
            raise OSError("synthetic fault")
        replace(link, destination)
        renamed = True
        raise OSError("synthetic fault")

    def inspect_target(path: Any, *args: Any, **kwargs: Any) -> Any:
        if renamed and fault == "uncertain-target":
            raise OSError("synthetic inaccessible target")
        return readlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_replace)
        patch.setattr(publisher.os, "readlink", inspect_target)
        if fault == "write":
            patch.setattr(
                publisher.os,
                "fsync",
                lambda _: (_ for _ in ()).throw(OSError("synthetic write fault")),
            )
        with pytest.raises(OSError):
            publisher.stage(bundle(2), tmp_path)
    target = (tmp_path / "current").resolve(strict=True)
    assert previous.exists() and (target / "db_password").read_text() == "synthetic-only"
    assert (target == previous) == (fault in {"before-rename", "write"})
    assert len(list(tmp_path.glob("v*"))) == (1 if target == previous else 2)
    assert not list(tmp_path.glob("*.link"))


@pytest.mark.parametrize("state", ["file", "escape", "dangling", "symlink-target"])
def test_vault_t04_unsafe_current_refused_before_writes(
    tmp_path: Path,
    ownership: list[tuple[int, int]],
    state: str,
) -> None:
    current = tmp_path / "current"
    if state == "file":
        current.write_text("synthetic")
    else:
        name = "../escape" if state == "escape" else "v1-" + "a" * 32
        if state == "symlink-target":
            (tmp_path / name).symlink_to(tmp_path / "elsewhere")
        current.symlink_to(name)
    with pytest.raises((publisher.DeliveryError, OSError)):
        publisher.stage(bundle(), tmp_path)
    assert not list(tmp_path.glob("v2-*"))


def test_vault_t09_cross_process_lock_and_release(tmp_path: Path) -> None:
    code = """import runpy,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
m=runpy.run_path(str(Path(sys.argv[1])/'sbam-sync-secrets.py'))
try:
 with m['activation_lock'](Path(sys.argv[2])): print('acquired')
except m['DeliveryError'] as e: print(str(e));sys.exit(2)
"""

    def attempt() -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed synthetic probe
            [sys.executable, "-c", code, str(SCRIPTS), str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    with publisher.activation_lock(tmp_path):
        result = attempt()
        assert result.returncode == 2 and result.stdout.strip() == "activation_busy"
    result = attempt()
    assert result.returncode == 0 and result.stdout.strip() == "acquired"


@pytest.mark.parametrize("state", ["symlink", "hardlink", "mode"])
def test_vault_t04_unsafe_lock_rejected(tmp_path: Path, state: str) -> None:
    source = tmp_path / "source"
    source.write_text("")
    lock = tmp_path / ".activation.lock"
    if state == "symlink":
        lock.symlink_to(source)
    elif state == "hardlink":
        source.chmod(0o600)
        os.link(source, lock)
    else:
        lock.write_text("")
        lock.chmod(0o644)
    with pytest.raises((publisher.DeliveryError, OSError)), publisher.activation_lock(tmp_path):
        pytest.fail("unsafe lock acquired")


def test_vault_t06_root_required_before_any_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(publisher.os, "geteuid", lambda: 1000)
    with pytest.raises(publisher.DeliveryError, match="root_required"):
        publisher.prepare("staging", "http://127.0.0.1:1", Path("/unavailable"))


@pytest.mark.parametrize("revoked", [False, True])
def test_vault_t06_t09_prepare_holds_lock_and_never_publishes_failed_delivery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    revoked: bool,
) -> None:
    events: list[str] = []
    monkeypatch.setattr(publisher, "ROOT", tmp_path)
    monkeypatch.setattr(publisher.os, "geteuid", lambda: 0)
    monkeypatch.setattr(Path, "read_text", lambda _: "synthetic mountinfo")
    monkeypatch.setattr(publisher, "protected_mount", lambda *_: events.append("preflight"))
    monkeypatch.setattr(publisher, "private_file", lambda *_, **__: "synthetic")

    @contextmanager
    def lock(_: Path) -> Any:
        events.append("locked")
        try:
            yield
        finally:
            events.append("unlocked")

    def delivered(*_: Any) -> Any:
        assert events[-1] == "locked"
        if not revoked:
            raise publisher.DeliveryError("vault_http_403")
        events.append("revoked")
        return bundle()

    def staged(*_: Any) -> Path:
        assert events[-1] == "revoked"
        events.append("published")
        return tmp_path / ("v1-" + "a" * 32)

    monkeypatch.setattr(publisher, "activation_lock", lock)
    monkeypatch.setattr(publisher, "deliver", delivered)
    monkeypatch.setattr(publisher, "stage", staged)
    if revoked:
        publisher.prepare("staging", "http://127.0.0.1:1", tmp_path)
        assert events == ["preflight", "locked", "revoked", "published", "unlocked"]
    else:
        with pytest.raises(publisher.DeliveryError):
            publisher.prepare("staging", "http://127.0.0.1:1", tmp_path)
        assert events == ["preflight", "locked", "unlocked"]
