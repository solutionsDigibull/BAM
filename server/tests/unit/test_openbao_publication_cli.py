"""#1348: the sbam-sync-secrets command line: exit codes, output shape, redaction, umask.

Synthetic only: `prepare` is replaced where a real mount, root or a vault would be needed, so
nothing here touches /run/sbam, /etc/sbam or a network.
"""

import importlib.util
import json
import os
import stat
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts/hosting"
SCRIPT = SCRIPTS / "sbam-sync-secrets.py"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location("openbao_publication_cli", SCRIPT)
assert SPEC and SPEC.loader
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)

SECRET = "SYNTHETIC-SECRET-VALUE"  # noqa: S105 - a fixture, never a real credential
ARGS = ["--environment", "staging"]


@pytest.fixture(autouse=True)
def isolated_process_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    """main() sets the umask and the core-dump limit of its process: keep pytest's own untouched."""
    before = os.umask(0o022)
    os.umask(before)
    limits: list[Any] = []
    monkeypatch.setattr(publisher.resource, "setrlimit", lambda *a: limits.append(a))
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", "/synthetic/credentials")
    yield limits
    os.umask(before)


def fake_prepare(monkeypatch: pytest.MonkeyPatch, generation: Path) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    def prepare(environment: str, address: str, credentials: Path) -> tuple[Any, Path]:
        calls.append((environment, address, credentials))
        return publisher.Bundle(7, {"db_password": SECRET}, f"X='{SECRET}'\n"), generation

    monkeypatch.setattr(publisher, "prepare", prepare)
    return calls


# --- success ----------------------------------------------------------------------------------


def test_vault_t04_success_prints_one_json_object_with_paths_and_no_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    generation = tmp_path / ("v7-" + "0" * 32)
    calls = fake_prepare(monkeypatch, generation)
    assert publisher.run(ARGS) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert out.count("\n") == 1
    shown = json.loads(out)
    assert shown == {
        "state": "STAGED",
        "version": 7,
        "generation": str(generation),
        "settings": str(generation / ".compose.env"),
    }
    assert SECRET not in out
    assert calls == [("staging", "https://127.0.0.1:8200", Path("/synthetic/credentials"))]


def test_vault_t04_main_disables_core_dumps_and_sets_a_private_umask(
    monkeypatch: pytest.MonkeyPatch,
    isolated_process_state: list[Any],
    tmp_path: Path,
) -> None:
    fake_prepare(monkeypatch, tmp_path)
    os.umask(0o277)
    publisher.main(ARGS)
    assert isolated_process_state == [(publisher.resource.RLIMIT_CORE, (0, 0))]
    assert os.umask(0o022) == 0o077


# --- argument parsing ---------------------------------------------------------------------------


def test_vault_t04_address_defaults_to_https_like_the_shipped_listener() -> None:
    args = publisher.parse_args(ARGS)
    assert args.address == "https://127.0.0.1:8200" and args.address.startswith("https://")
    hcl = (SCRIPTS.parent.parent / "compose/hosting/openbao.hcl").read_text(encoding="utf-8")
    assert "tls_cert_file" in hcl and "tls_disable" not in hcl  # the listener is TLS only


def test_vault_t04_an_explicit_address_overrides_the_default() -> None:
    args = publisher.parse_args([*ARGS, "--address", "http://127.0.0.1:18200"])
    assert args.address == "http://127.0.0.1:18200"


@pytest.mark.parametrize(
    "argv", [[], ["--address", "https://x"], ["--environment", "production"], ["--environment"]]
)
def test_vault_t04_environment_is_required_and_closed_set(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stop:
        publisher.parse_args(argv)
    assert stop.value.code == 2
    capsys.readouterr()


@pytest.mark.parametrize("environment", ["dev", "staging", "prod"])
def test_vault_t04_each_environment_is_accepted(environment: str) -> None:
    assert publisher.parse_args(["--environment", environment]).environment == environment


# --- failure: exit codes and redaction ----------------------------------------------------------


def test_vault_t04_a_delivery_error_exits_1_with_only_its_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def prepare(*_: Any) -> None:
        raise publisher.DeliveryError("vault_not_ready")

    monkeypatch.setattr(publisher, "prepare", prepare)
    assert publisher.run(ARGS) == 1
    out, err = capsys.readouterr()
    assert out == "" and err == "Secret staging failed: vault_not_ready\n"


def test_vault_t04_an_unexpected_error_reports_only_its_class_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def prepare(*_: Any) -> None:
        raise RuntimeError(f"{SECRET} at /etc/sbam/secret-inventory")

    monkeypatch.setattr(publisher, "prepare", prepare)
    assert publisher.run(ARGS) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "Secret staging failed: publication_unavailable (RuntimeError)\n"
    assert SECRET not in err and "/etc/sbam" not in err


def test_vault_t04_a_missing_credentials_directory_has_a_fixed_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CREDENTIALS_DIRECTORY")
    called: list[Any] = []
    monkeypatch.setattr(publisher, "prepare", lambda *a: called.append(a))
    assert publisher.run(ARGS) == 1
    assert capsys.readouterr().err == "Secret staging failed: credentials_directory_missing\n"
    assert called == []  # refused before anything is read or contacted


def test_vault_t04_an_empty_credentials_directory_is_missing_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", "")
    with pytest.raises(publisher.DeliveryError, match="credentials_directory_missing"):
        publisher.credentials_directory()


def test_vault_t04_an_unreadable_credential_never_reaches_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    role = tmp_path / "openbao-role-id"
    role.write_text(SECRET)
    role.chmod(0o400)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    if os.geteuid() == 0:  # the file would be valid for root: make it unsafe
        role.chmod(0o444)

    def prepare(_: str, __: str, credentials: Path) -> None:
        publisher.private_file(credentials / "openbao-role-id", credential=True)

    monkeypatch.setattr(publisher, "prepare", prepare)
    assert publisher.run(ARGS) == 1
    _, err = capsys.readouterr()
    assert err == "Secret staging failed: unsafe_input_file\n"
    assert SECRET not in err and str(tmp_path) not in err


@pytest.mark.skipif(os.geteuid() == 0, reason="root passes the root check")
def test_vault_t04_the_real_prepare_refuses_non_root_before_touching_anything(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert publisher.run(ARGS) == 1
    assert capsys.readouterr().err == "Secret staging failed: root_required\n"


# --- the real command as a subprocess -----------------------------------------------------------


def command(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv, synthetic environment
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def base_env() -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(SCRIPTS)}


def test_vault_t04_the_command_without_credentials_directory_exits_1_with_the_fixed_code() -> None:
    done = command(*ARGS, env=base_env())
    assert done.returncode == 1 and done.stdout == ""
    assert done.stderr == "Secret staging failed: credentials_directory_missing\n"


def test_vault_t04_the_command_with_a_bad_argument_exits_2() -> None:
    done = command("--environment", "nowhere", env=base_env())
    assert done.returncode == 2 and done.stdout == ""


@pytest.mark.skipif(os.geteuid() == 0, reason="root passes the root check")
def test_vault_t04_the_command_exits_1_without_root_and_prints_no_traceback() -> None:
    done = command(*ARGS, env={**base_env(), "CREDENTIALS_DIRECTORY": "/synthetic"})
    assert done.returncode == 1 and done.stdout == ""
    assert done.stderr == "Secret staging failed: root_required\n"


def test_vault_t09_a_hostile_umask_cannot_make_the_lock_unsafe(tmp_path: Path) -> None:
    # The same hostile umask (0o277) is applied to both children. Without main()'s own umask the
    # lock file is created 0o400 and refused as unsafe_lock; through main() it is 0o600 and held.
    driver = tmp_path / "driver.py"
    driver.write_text(
        textwrap.dedent(f"""
            import importlib.util, json, os, resource, sys
            from pathlib import Path
            sys.path.insert(0, {str(SCRIPTS)!r})
            spec = importlib.util.spec_from_file_location("p", {str(SCRIPT)!r})
            p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
            root = Path(sys.argv[2])
            os.umask(0o277)
            if sys.argv[1] == "bare":
                try:
                    with p.activation_lock(root):
                        pass
                    print(json.dumps({{"lock": "ok"}}))
                except p.DeliveryError as error:
                    print(json.dumps({{"lock": str(error)}}))
            else:
                def prepare(environment, address, credentials):
                    with p.activation_lock(root):
                        return p.Bundle(1, {{}}, ""), root
                p.prepare = prepare
                os.environ["CREDENTIALS_DIRECTORY"] = "/synthetic"
                sys.exit(p.run(["--environment", "dev"]))
            """),
        encoding="utf-8",
    )
    bare_root, main_root = tmp_path / "bare", tmp_path / "main"
    bare_root.mkdir()
    main_root.mkdir()
    bare = subprocess.run(  # noqa: S603
        [sys.executable, str(driver), "bare", str(bare_root)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert json.loads(bare.stdout) == {"lock": "unsafe_lock"}, bare.stderr
    assert stat.S_IMODE((bare_root / ".activation.lock").stat().st_mode) == 0o400

    through_main = subprocess.run(  # noqa: S603
        [sys.executable, str(driver), "main", str(main_root)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert through_main.returncode == 0, through_main.stderr
    assert json.loads(through_main.stdout)["state"] == "STAGED"
    assert stat.S_IMODE((main_root / ".activation.lock").stat().st_mode) == 0o600
