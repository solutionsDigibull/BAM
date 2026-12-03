"""HOST-T01..T05: synthetic host identity/swap/health; no daemon, credentials or Docker."""

import hashlib
import importlib
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts/hosting"
sys.path.insert(0, str(SCRIPTS))
host = importlib.import_module("openbao_host")


@pytest.fixture
def synthetic(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    props = {
        "ActiveState": "active",
        "User": "openbao",
        "ControlGroup": host.CGROUP,
        "MainPID": "4321",
    }
    health: dict[str, Any] = {
        "initialized": True,
        "sealed": False,
        "standby": False,
        "version": host.VERSION,
    }
    data: dict[str, Any] = {
        "properties": props,
        "health": health,
        "swap_max": "0\n",
        "swap_current": "0\n",
        "uid": 42,
    }
    monkeypatch.setattr(host.os, "geteuid", lambda: 0)

    def systemctl(*args: Any, **kwargs: Any) -> Any:
        assert args[0][0] == "/usr/bin/systemctl" and kwargs["timeout"] == 3
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
        return SimpleNamespace(stdout="\n".join(f"{k}={v}" for k, v in props.items()))

    monkeypatch.setattr(host.subprocess, "run", systemctl)
    monkeypatch.setattr(host, "process_stamp", lambda _: "1234")
    monkeypatch.setattr(host.pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=data["uid"]))
    text = Path.read_text

    def read_text(path: Path, *args: Any, **kwargs: Any) -> str:
        values: dict[str, str] = {
            "/proc/4321/status": "Uid:\t42\t42\t42\t42\n",
            "/proc/4321/cgroup": f"0::{host.CGROUP}\n",
            f"/sys/fs/cgroup{host.CGROUP}/memory.swap.max": data["swap_max"],
            f"/sys/fs/cgroup{host.CGROUP}/memory.swap.current": data["swap_current"],
        }
        return values[str(path)] if str(path) in values else text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    read_bytes = Path.read_bytes
    monkeypatch.setattr(
        Path,
        "read_bytes",
        lambda p: (
            b"/usr/local/bin/bao\0server\0-config=/etc/openbao/openbao.hcl\0"
            if str(p) == "/proc/4321/cmdline"
            else read_bytes(p)
        ),
    )
    original_stat = Path.stat
    monkeypatch.setattr(
        Path,
        "stat",
        lambda p, **kw: (
            SimpleNamespace(st_dev=1, st_ino=2)
            if str(p) == "/proc/4321/exe"
            else original_stat(p, **kw)
        ),
    )

    def trusted(path: Path, limit: int) -> Any:
        values: dict[Path, bytes] = {
            host.BINARY: b"synthetic-binary",
            host.DIGEST: hashlib.sha256(b"synthetic-binary").hexdigest().encode(),
            host.CONFIG: b"synthetic-config",
        }
        return values[path], SimpleNamespace(st_dev=1, st_ino=2)

    monkeypatch.setattr(host, "trusted", trusted)
    monkeypatch.setattr(host, "CONFIG_SHA256", hashlib.sha256(b"synthetic-config").hexdigest())

    class Vault:
        def __init__(self, address: str) -> None:
            assert address == "https://127.0.0.1:8200"

        def request(self, path: str) -> dict[str, Any]:
            assert path == "sys/health"
            return health

    monkeypatch.setattr(host, "Vault", Vault)
    return data


def test_host_t01_complete_synthetic_gate(
    synthetic: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert host.main() == 0
    assert capsys.readouterr().out == "OPENBAO_HOST_READY\n"


@pytest.mark.parametrize(
    "key,value",
    [
        ("ActiveState", "inactive"),
        ("User", "root"),
        ("ControlGroup", "/other"),
        ("MainPID", "0"),
        ("MainPID", "1"),
        ("MainPID", "../../secret"),
    ],
)
def test_host_t02_wrong_process(synthetic: dict[str, Any], key: str, value: str) -> None:
    synthetic["properties"][key] = value
    with pytest.raises(host.DeliveryError, match=r"^host_process_identity$"):
        host.check()


@pytest.mark.parametrize(
    "maximum,current",
    [
        ("max", "0"),
        ("1", "0"),
        ("0", "1"),
        ("", "0"),
        ("0", ""),
        ("0 0", "0"),
        ("-1", "0"),
    ],
)
def test_host_t03_swap_not_protected(synthetic: dict[str, Any], maximum: str, current: str) -> None:
    synthetic.update(swap_max=maximum, swap_current=current)
    with pytest.raises(host.DeliveryError, match=r"^host_swap_not_zero$"):
        host.check()


@pytest.mark.parametrize(
    "key,value",
    [
        ("initialized", False),
        ("initialized", 1),
        ("sealed", True),
        ("sealed", 0),
        ("standby", True),
        ("version", "2.6.0"),
        ("version", "2.7.0"),
        ("version", None),
    ],
)
def test_host_t04_invalid_health(synthetic: dict[str, Any], key: str, value: Any) -> None:
    synthetic["health"][key] = value
    with pytest.raises(host.DeliveryError, match=r"^host_not_ready$"):
        host.check()


def test_host_t02_changed_process(
    synthetic: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    stamps = iter(["1234", "4321"])
    monkeypatch.setattr(host, "process_stamp", lambda _: next(stamps))
    with pytest.raises(host.DeliveryError, match=r"^host_process_changed$"):
        host.check()


@pytest.mark.parametrize(
    "mode,uid,valid",
    [
        (stat.S_IFREG | 0o666, 0, False),
        (stat.S_IFREG | 0o644, 1, False),
        (stat.S_IFIFO | 0o600, 0, False),
        (stat.S_IFREG | 0o600, 0, True),
    ],
)
def test_host_t02_untrusted_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int, uid: int, valid: bool
) -> None:
    path = tmp_path / "fixture"
    path.write_text("synthetic")
    monkeypatch.setattr(
        Path, "lstat", lambda _: SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
    )
    monkeypatch.setattr(
        host.os, "fstat", lambda _: SimpleNamespace(st_mode=mode, st_uid=uid, st_size=9)
    )
    if valid:
        assert host.trusted(path, 10)[0] == b"synthetic"
    else:
        with pytest.raises(host.DeliveryError, match=r"^host_untrusted_file$"):
            host.trusted(path, 10)


def test_host_t05_fixed_cli_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def failed() -> None:
        raise OSError("synthetic-private-input")

    monkeypatch.setattr(host, "check", failed)
    assert host.main() == 1
    assert capsys.readouterr().out == "host_probe_failed\n"


def test_host_t05_artifact_contract() -> None:
    root = SCRIPTS.parents[1]
    config = (root / "compose/hosting/openbao.hcl").read_bytes()
    assert hashlib.sha256(config).hexdigest() == host.CONFIG_SHA256
    assert b'address = "127.0.0.1:8200"' in config
    assert b'cluster_address = "127.0.0.1:8201"' in config
    assert b"tls_disable" not in config and b'storage "raft"' in config
    unit = (root / "compose/hosting/openbao.service").read_text()
    for value in (
        "User=openbao",
        "Group=openbao",
        "MemorySwapMax=0",
        "LimitCORE=0",
        "KillMode=control-group",
        "StateDirectoryMode=0700",
    ):
        assert value in unit
    assert "ExecStartPost" not in unit  # Sealed daemon must stay available for operator unseal.
    assert "EnvironmentFile" not in unit


@pytest.mark.parametrize("case", ["binary", "config", "digest", "inode"])
def test_host_t02_artifact_mismatch(
    synthetic: dict[str, Any], monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    original = host.trusted

    def changed(path: Path, limit: int) -> Any:
        value, info = original(path, limit)
        if (case, path) in (
            ("binary", host.BINARY),
            ("config", host.CONFIG),
            ("digest", host.DIGEST),
        ):
            value = b"wrong-artifact"
        if case == "inode" and path == host.BINARY:
            info = SimpleNamespace(st_dev=1, st_ino=999)
        return value, info

    monkeypatch.setattr(host, "trusted", changed)
    with pytest.raises(host.DeliveryError, match=r"^host_artifact_identity$"):
        host.check()


def test_host_t03_missing_control_fails_redacted(
    synthetic: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    original = Path.read_text

    def missing(path: Path, *args: Any, **kwargs: Any) -> str:
        if path.name == "memory.swap.max":
            raise FileNotFoundError("synthetic-private-path")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", missing)
    assert host.main() == 1
    assert capsys.readouterr().out == "host_probe_failed\n"
