"""Integration tests run against the Compose stack on its published 127.0.0.1 ports (TD §19.3).

`make test-int` brings the stack up and runs `pytest -m integration`. Host ports come from the same
env vars as compose/.env (`API_PORT`, ...). If the stack isn't reachable the tests skip, so they
never need Docker by accident.
"""

import json
import os
import socket
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
# Relative to the repo root, like the Makefile's ENV_FILE (pytest itself runs from server/).
ENV_FILE = str(REPO / os.environ.get("ENV_FILE", "compose/.env"))

DOCKER_COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    ENV_FILE,
    "-f",
    str(REPO / "compose/compose.yaml"),
]

Compose = Callable[..., subprocess.CompletedProcess[str]]


def port(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def is_open(p: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", p)) == 0


def is_sbam(body: bytes) -> bool:
    """True when `body` is SBAM's `/health/ready` report: `{"status": ..., "checks": {...}}`."""
    try:
        report = json.loads(body)
    except ValueError:
        return False
    return (
        isinstance(report, dict)
        and report.get("status") in ("ok", "fail")
        and isinstance(report.get("checks"), dict)
    )


def _answers_as_sbam(p: int) -> bool:
    """An open port is not proof: another project may own it. Ask `/health/ready` who answers."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{p}/health/ready", timeout=5) as r:
            return is_sbam(r.read())
    except urllib.error.HTTPError as exc:  # 503 is SBAM reporting a failing dependency
        return is_sbam(exc.read())
    except OSError:
        return False


@pytest.fixture(scope="session", autouse=True)
def _stack_up() -> None:
    api_port = port("API_PORT", 8000)
    if not is_open(api_port):
        # CI's compose-smoke must never pass by skipping: there the stack is required.
        if os.environ.get("CI"):
            pytest.fail("Compose stack is not running in CI (make up failed?)")
        pytest.skip("Compose stack is not running (make up)")
    if not _answers_as_sbam(api_port):
        pytest.fail(
            f"127.0.0.1:{api_port} is open but is not the SBAM API (/health/ready has no SBAM "
            "report). Another project may own the port: stop it or set API_PORT."
        )


@pytest.fixture(scope="session")
def compose() -> Compose:
    """Run `docker compose <args>` against the stack and return the result (never raises)."""

    def run(*args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        cmd = [*DOCKER_COMPOSE, *args]
        return subprocess.run(  # noqa: S603 - fixed docker argv, no shell
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )

    return run
