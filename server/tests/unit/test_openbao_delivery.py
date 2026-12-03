"""#1345: bounded local Vault transport and strict, non-publishing runtime snapshots."""

import importlib.util
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/hosting/openbao_runtime.py"
SPEC = importlib.util.spec_from_file_location("openbao_runtime", SCRIPT)
assert SPEC and SPEC.loader
runtime = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = runtime
SPEC.loader.exec_module(runtime)
NAMES = {"otp_hmac_key", "login_otp_hmac_key", "db_password"}
APPROVED = {"SBAM_PORTAL_HOST"}


def response() -> dict[str, Any]:
    return {
        "data": {
            "metadata": {"version": 7, "destroyed": False, "deletion_time": ""},
            "data": {
                "schema_version": 1,
                "environment": "staging",
                "secrets": {
                    "otp_hmac_key": "00" * 32,
                    "login_otp_hmac_key": "11" * 32,
                    "db_password": "synthetic-only",
                },
                "settings": {"SBAM_PORTAL_HOST": "portal.fixture.test"},
            },
        }
    }


@pytest.mark.parametrize(
    "path,value",
    [
        (("metadata", "version"), True),
        (("metadata", "version"), 0),
        (("metadata", "destroyed"), True),
        (("metadata", "deletion_time"), "deleted"),
        (("data", "schema_version"), True),
        (("data", "schema_version"), 2),
        (("data", "environment"), "prod"),
        (("data", "extra"), "not-approved"),
        (("data", "secrets", "db_password"), ""),
        (("data", "secrets", "db_password"), 123),
        (("data", "secrets", "db_password"), "line\nbreak"),
        (("data", "secrets", "db_password"), "\ud800"),
        (("data", "secrets", "db_password"), "x" * 65537),
        (("data", "secrets", "otp_hmac_key"), "short"),
        (("data", "secrets", "otp_hmac_key"), "11" * 32),
        (("data", "settings", "SBAM_PORTAL_HOST"), "quote'"),
        (("data", "settings", "SBAM_PORTAL_HOST"), "line\nbreak"),
        (("data", "settings", "SBAM_PORTAL_HOST"), 123),
        (("data", "settings", "SBAM_PORTAL_HOST"), "\ud800"),
    ],
    ids=lambda value: "/".join(value) if isinstance(value, tuple) else type(value).__name__,
)
def test_vault_t03_invalid_snapshot_rejected(path: tuple[str, ...], value: Any) -> None:
    data = response()["data"]
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(runtime.DeliveryError):
        runtime.decode({"data": data}, "staging", NAMES, APPROVED)


@pytest.mark.parametrize(
    "name", ["COMPOSE_FILE", "DOCKER_HOST", "SBAM_API_IMAGE", "PATH", "SBAM_SECRETS_DIR"]
)
def test_vault_t03_deployment_controls_cannot_come_from_vault(name: str) -> None:
    data = response()
    data["data"]["data"]["settings"] = {name: "synthetic"}
    with pytest.raises(runtime.DeliveryError, match="invalid_setting"):
        runtime.decode(data, "staging", NAMES, {name})


@pytest.mark.parametrize("section", ["secrets", "settings"])
def test_vault_t03_missing_and_extra_inventory_rejected(section: str) -> None:
    data = response()
    data["data"]["data"][section].pop(next(iter(data["data"]["data"][section])))
    with pytest.raises(runtime.DeliveryError, match="inventory"):
        runtime.decode(data, "staging", NAMES, APPROVED)
    data = response()
    data["data"]["data"][section]["unexpected"] = "synthetic"
    with pytest.raises(runtime.DeliveryError):
        runtime.decode(data, "staging", NAMES, APPROVED)


@pytest.mark.parametrize("name", ["../escape", ".compose.env", "UPPER", "path/key"])
def test_vault_t03_unsafe_secret_name_rejected_even_if_inventory_matches(name: str) -> None:
    data = response()
    values = data["data"]["data"]["secrets"]
    values[name] = values.pop("db_password")
    with pytest.raises(runtime.DeliveryError, match="invalid_secret"):
        runtime.decode(data, "staging", set(values), APPROVED)


def test_vault_t05_snapshot_is_coherent_immutable_and_masked() -> None:
    data = response()
    bundle = runtime.decode(data, "staging", NAMES, APPROVED)
    assert bundle.version == 7 and "SBAM_PORTAL_HOST=" in bundle.settings
    key = "db_password"
    data["data"]["data"]["secrets"][key] = "changed"
    assert bundle.secrets[key] == "synthetic-only"
    with pytest.raises(TypeError):
        bundle.secrets[key] = "changed"
    assert "synthetic-only" not in repr(bundle) and "portal.fixture.test" not in repr(bundle)


@contextmanager
def endpoint(
    body: bytes = b"{}",
    *,
    status: int = 200,
    location: str | None = None,
    seen: list[str] | None = None,
) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if seen is not None:
                seen.append(self.path)  # no credentials, headers or bodies retained
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET  # noqa: N815 - BaseHTTPRequestHandler dispatch name

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_vault_t02_redirect_destination_receives_zero_requests(login: bool, status: int) -> None:
    seen: list[str] = []
    with endpoint(seen=seen) as sink, endpoint(status=status, location=sink) as origin:
        with pytest.raises(runtime.DeliveryError, match="vault_redirect"):
            runtime.Vault(origin).request(
                "auth/approle/login" if login else "secret/data/runtime",
                body={"role_id": "synthetic", "secret_id": "synthetic"} if login else None,
                token=None if login else "synthetic-token",
            )
    assert seen == []


def test_vault_t02_proxy_environment_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    with endpoint(seen=seen) as proxy, endpoint(b'{"ok":true}') as origin:
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("HTTP_PROXY", proxy)
        monkeypatch.setenv("no_proxy", "")
        monkeypatch.setenv("NO_PROXY", "")
        assert runtime.Vault(origin).request("synthetic")["ok"] is True
    assert seen == []


@pytest.mark.parametrize(
    "body,status",
    [
        (b"private-synthetic-body", 403),
        (b"private-synthetic-body", 200),
        (b'{"duplicate":1,"duplicate":2}', 200),
        (b"x" * (1024 * 1024 + 1), 200),
        (b"[" * 2000 + b"]" * 2000, 200),
    ],
    ids=["http-error", "invalid-json", "duplicate-field", "oversize", "deep-json"],
)
def test_vault_t03_t08_remote_payload_is_bounded_and_not_in_errors(
    body: bytes, status: int
) -> None:
    with endpoint(body, status=status) as origin:
        with pytest.raises(runtime.DeliveryError) as error:
            runtime.Vault(origin).request("synthetic")
    assert "private-synthetic-body" not in str(error.value)


@pytest.mark.parametrize(
    "address",
    [
        "http://example.test",
        "http://192.168.1.1",
        "http://@127.0.0.1",
        "http://127.0.0.1/path",
        "http://127.0.0.1?query",
        "http://[invalid",
        "http://127.0.0.1\n",
        " http://127.0.0.1",
        "http://127.0.0.1:0",
    ],
)
def test_vault_t02_unapproved_origin_rejected_without_connection(address: str) -> None:
    with pytest.raises(runtime.DeliveryError, match="invalid_vault_origin"):
        runtime.Vault(address)


@pytest.mark.parametrize(
    "failure", ["none", "health", "auth", "ttl", "ttl-long", "ttl-bool", "schema", "revoke"]
)
def test_vault_t01_t05_auth_fetch_and_revoke_boundary(failure: str) -> None:
    calls: list[str] = []

    class FakeVault:
        def ready(self) -> None:
            if failure == "health":
                raise runtime.DeliveryError("vault_not_ready")

        def request(self, path: str, **kwargs: Any) -> dict[str, Any]:
            calls.append(path)
            if path == "auth/approle/login":
                if failure == "auth":
                    raise runtime.DeliveryError("vault_http_403")
                return {
                    "auth": {
                        "client_token": "synthetic-token",
                        "lease_duration": {"ttl": 0, "ttl-long": 301, "ttl-bool": True}.get(
                            failure, 60
                        ),
                    }
                }
            if path == "auth/token/revoke-self":
                if failure == "revoke":
                    raise runtime.DeliveryError("vault_http_403")
                return {}
            data = response()
            if failure == "schema":
                data["data"]["data"]["schema_version"] = 2
            return data

    if failure == "none":
        assert (
            runtime.deliver(
                FakeVault(),
                "staging",
                runtime.Credentials("synthetic-role", "synthetic-secret"),
                NAMES,
                APPROVED,
            ).version
            == 7
        )
    else:
        with pytest.raises(runtime.DeliveryError):
            runtime.deliver(
                FakeVault(),
                "staging",
                runtime.Credentials("synthetic-role", "synthetic-secret"),
                NAMES,
                APPROVED,
            )
    if failure not in {"health", "auth"}:
        assert calls[-1] == "auth/token/revoke-self"
    if failure == "none":
        assert calls == [
            "auth/approle/login",
            "secret/data/bam/staging/runtime",
            "auth/token/revoke-self",
        ]


def test_vault_t01_health_wait_is_bounded() -> None:
    with pytest.raises(runtime.DeliveryError, match="vault_not_ready"):
        runtime.Vault("http://127.0.0.1:1").ready(timeout=0)


@pytest.mark.parametrize(
    "field,value", [("initialized", False), ("sealed", True), ("standby", True)]
)
def test_vault_t01_non_ready_health_cannot_pass(
    monkeypatch: pytest.MonkeyPatch, field: str, value: bool
) -> None:
    ticks = iter([0, 0, 1])
    monkeypatch.setattr(
        runtime, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None)
    )
    client = runtime.Vault("http://127.0.0.1:1")
    health = {"initialized": True, "sealed": False, "standby": False, field: value}
    monkeypatch.setattr(client, "request", lambda _: health)
    with pytest.raises(runtime.DeliveryError, match="vault_not_ready"):
        client.ready(timeout=1)


def test_vault_t03_environment_path_cannot_be_injected() -> None:
    with pytest.raises(runtime.DeliveryError, match="invalid_environment"):
        runtime.deliver(
            None,
            "staging/../../prod",
            runtime.Credentials("synthetic-role", "synthetic-secret"),
            NAMES,
            APPROVED,
        )


def test_vault_t08_credential_representation_is_masked() -> None:
    value = runtime.Credentials("synthetic-role", "synthetic-secret")
    assert "synthetic-role" not in repr(value) and "synthetic-secret" not in repr(value)


@pytest.mark.parametrize(
    "bad", ["", " ", "line\nbreak", "x" * 4097, None], ids=lambda value: type(value).__name__
)
def test_vault_t01_invalid_credentials_fail_before_contact(bad: Any) -> None:
    with pytest.raises(runtime.DeliveryError, match="invalid_credentials"):
        runtime.deliver(
            None, "staging", runtime.Credentials("synthetic-role", bad), NAMES, APPROVED
        )
