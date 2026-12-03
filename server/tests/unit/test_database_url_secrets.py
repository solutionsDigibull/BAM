"""#1359: synthetic passwords through the actual entrypoint wrapper; no database or mail."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[3] / "compose/secrets/with-secrets.sh"
PROBE = """
import json, os
from sqlalchemy.engine import make_url
url = make_url(os.environ['DATABASE_URL'])
print(json.dumps({
    'host': url.host, 'database': url.database, 'driver': url.drivername,
    'port': url.port, 'query': dict(url.query),
    'matches': url.password == os.environ['EXPECTED_SYNTHETIC'],
    'file_unset': os.environ['EXPECTED_POINTER'] not in os.environ,
    'template_unset': 'DATABASE_URL_TEMPLATE' not in os.environ,
}))
"""


def run(env: dict[str, str], *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed wrapper and synthetic test-owned argv
        ["/bin/sh", str(WRAPPER), *argv],
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("principal", ["SBAM_DB_PASSWORD", "SBAM_APP_DB_PASSWORD"])
@pytest.mark.parametrize(
    "password",
    [
        "synthetic-safe",
        "synthetic@user/path?query#fragment",
        "synthetic%2F:+&=",
        "space fixture",
        "unicodé秘密",
        "$(touch NEVER_EXECUTE)",
        "`touch NEVER_EXECUTE`",
        "quote'\"fixture",
    ],
    ids=[
        "unreserved",
        "url-delimiters",
        "percent-and-punctuation",
        "spaces",
        "unicode",
        "shell-substitution",
        "shell-backticks",
        "quotes",
    ],
)
def test_urlpass_t01_t02_real_wrapper_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, principal: str, password: str
) -> None:
    monkeypatch.chdir(tmp_path)
    secret = tmp_path / "password"
    secret.write_text(password + "\n")
    pointer = principal + "_FILE"
    result = run(
        {
            pointer: str(secret),
            "DATABASE_URL_TEMPLATE": f"postgresql+psycopg://sbam:__{principal}__@postgres:5432/sbam?sslmode=require",
            "EXPECTED_SYNTHETIC": password,
            "EXPECTED_POINTER": pointer,
        },
        sys.executable,
        "-c",
        PROBE,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "host": "postgres",
        "database": "sbam",
        "driver": "postgresql+psycopg",
        "port": 5432,
        "query": {"sslmode": "require"},
        "matches": True,
        "file_unset": True,
        "template_unset": True,
    }
    assert not result.stderr
    assert not Path("NEVER_EXECUTE").exists()


def test_urlpass_t03_encoder_failure_is_redacted_and_does_not_exec(tmp_path: Path) -> None:
    encoder = tmp_path / "python3"
    argv = tmp_path / "argv"
    secret = "synthetic-private-reserved@/value"  # noqa: S105 - synthetic fixture
    encoder.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$CAPTURE_ARGV"\n'
        'cat >&2\nprintf "partial-encoded%%40value"\nexit 9\n'
    )
    encoder.chmod(0o700)
    result = run(
        {
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "CAPTURE_ARGV": str(argv),
            "SBAM_APP_DB_PASSWORD": secret,
            "DATABASE_URL_TEMPLATE": "postgresql://sbam:__SBAM_APP_DB_PASSWORD__@postgres/sbam",
        },
        "/bin/sh",
        "-c",
        "echo ENTRYPOINT_RAN",
    )
    assert result.returncode == 78
    assert result.stdout == ""
    assert result.stderr.strip() == "with-secrets: database password encoding failed"
    assert secret not in argv.read_text() and "partial-encoded" not in argv.read_text()


def test_urlpass_t04_missing_file_never_executes(tmp_path: Path) -> None:
    result = run({"SBAM_DB_PASSWORD_FILE": str(tmp_path / "missing")}, "echo", "ENTRYPOINT_RAN")
    assert result.returncode == 78
    assert "ENTRYPOINT_RAN" not in result.stdout


def test_urlpass_t04_no_template_preserves_exec_arguments() -> None:
    result = run({}, "/bin/sh", "-c", 'printf "%s|" "$@"', "arg0", "a b", "c")
    assert result.returncode == 0 and result.stdout == "a b|c|"
