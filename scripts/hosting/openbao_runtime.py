"""Strict versioned runtime-bundle client. Publication and activation are separate boundaries."""

import ipaddress
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_BYTES = 1024 * 1024
OTP_KEYS = {"otp_hmac_key", "login_otp_hmac_key"}


class DeliveryError(RuntimeError):
    """Messages are fixed diagnostic codes, never input or remote response text."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise DeliveryError("invalid_object")
    return value


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DeliveryError("duplicate_field")
        result[key] = value
    return result


class Vault:
    def __init__(self, address: str) -> None:
        if any(ord(char) < 33 or ord(char) == 127 for char in address):
            raise DeliveryError("invalid_vault_origin")
        try:
            parsed = urlsplit(address)
            local = ipaddress.ip_address(parsed.hostname or "").is_loopback
            valid_port = parsed.port is None or 0 < parsed.port < 65536
        except ValueError:
            raise DeliveryError("invalid_vault_origin") from None
        if (
            not local
            or not valid_port
            or parsed.scheme not in {"http", "https"}
            or any(
                (
                    parsed.username is not None,
                    parsed.password is not None,
                    parsed.query,
                    parsed.fragment,
                    parsed.path not in {"", "/"},
                )
            )
        ):
            raise DeliveryError("invalid_vault_origin")
        self.address = address.rstrip("/")
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, path: str, *, body: Any = None, token: str | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Vault-Token"] = token
        payload = json.dumps(body).encode() if body is not None else None
        try:
            with self.http.open(
                Request(  # noqa: S310 - origin restricts HTTP(S) loopback
                    f"{self.address}/v1/{path}", payload, headers
                ),
                timeout=5,
            ) as response:
                if response.status == 204:
                    return {}
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise DeliveryError("response_too_large")
            return mapping(json.loads(raw, object_pairs_hook=unique_object))
        except HTTPError as error:
            code = error.code
            error.close()
            raise DeliveryError(
                "vault_redirect" if 300 <= code < 400 else f"vault_http_{code}"
            ) from None
        except (URLError, OSError, ValueError, RecursionError):
            raise DeliveryError("vault_request") from None

    def ready(self, timeout: float = 120) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                health = self.request("sys/health")
                if (
                    health.get("initialized") is True
                    and health.get("sealed") is False
                    and health.get("standby") is False
                ):
                    return
            except DeliveryError as error:
                if str(error) == "vault_redirect":
                    raise
            time.sleep(2)
        raise DeliveryError("vault_not_ready")


@dataclass(frozen=True)
class Credentials:
    role_id: str = field(repr=False)
    secret_id: str = field(repr=False)


@dataclass(frozen=True)
class Bundle:
    version: int
    secrets: Mapping[str, str] = field(repr=False)
    settings: str = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "secrets", MappingProxyType(dict(self.secrets)))


def text_bytes(value: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeError:
        raise DeliveryError("invalid_text_encoding") from None


def decode(response: Any, environment: str, names: set[str], approved: set[str]) -> Bundle:
    if environment not in {"dev", "staging", "prod"}:
        raise DeliveryError("invalid_environment")
    envelope = mapping(mapping(response).get("data"))
    data, metadata = mapping(envelope.get("data")), mapping(envelope.get("metadata"))
    version = metadata.get("version")
    if (
        type(version) is not int
        or version < 1
        or metadata.get("destroyed") is not False
        or metadata.get("deletion_time") != ""
    ):
        raise DeliveryError("invalid_version")
    if (
        set(data) != {"schema_version", "environment", "secrets", "settings"}
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
        or data["environment"] != environment
    ):
        raise DeliveryError("invalid_bundle")
    values, settings = mapping(data["secrets"]), mapping(data["settings"])
    if not OTP_KEYS <= names or set(values) != names or not settings or set(settings) != approved:
        raise DeliveryError("inventory_mismatch")
    for name, value in values.items():
        if (
            re.fullmatch(r"[a-z][a-z0-9_]*", name) is None
            or not isinstance(value, str)
            or not value
            or text_bytes(value) > 65536
            or any(char in value for char in "\r\n\0")
        ):
            raise DeliveryError("invalid_secret")
    if (
        any(re.fullmatch(r"[0-9a-fA-F]{64}", values[name]) is None for name in OTP_KEYS)
        or values["otp_hmac_key"].lower() == values["login_otp_hmac_key"].lower()
    ):
        raise DeliveryError("invalid_otp_keys")
    lines = []
    for name, value in sorted(settings.items()):
        if (
            re.fullmatch(r"[A-Z][A-Z0-9_]*", name) is None
            or name.startswith(("COMPOSE_", "DOCKER_"))
            or name.endswith("_IMAGE")
            or name
            in {
                "PATH",
                "PYTHONPATH",
                "LD_PRELOAD",
                "SBAM_SECRETS_DIR",
                "SBAM_RELEASES",
                "SBAM_ENV_FILE",
                "SBAM_SECRET_GID",
                "SBAM_PROFILES",
                "SBAM_DEPLOY_ENV",
                "CREDENTIALS_DIRECTORY",
            }
            or not isinstance(value, str)
            or text_bytes(value) > 65536
            or any(char in value for char in "\r\n\0'\\")
        ):
            raise DeliveryError("invalid_setting")
        lines.append(f"{name}='{value}'\n")
    return Bundle(version, values, "".join(lines))


def deliver(
    vault: Vault,
    environment: str,
    credentials: Credentials,
    names: set[str],
    approved: set[str],
) -> Bundle:
    if environment not in {"dev", "staging", "prod"}:
        raise DeliveryError("invalid_environment")
    if any(
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 4096
        or any(char in value for char in "\r\n\0")
        for value in (credentials.role_id, credentials.secret_id)
    ):
        raise DeliveryError("invalid_credentials")
    vault.ready()
    auth = vault.request(
        "auth/approle/login",
        body={"role_id": credentials.role_id, "secret_id": credentials.secret_id},
    )
    authenticated = mapping(auth.get("auth"))
    token = authenticated.get("client_token")
    if (
        not isinstance(token, str)
        or not token
        or len(token) > 4096
        or any(char in token for char in "\r\n\0")
    ):
        raise DeliveryError("invalid_token")
    try:
        ttl = authenticated.get("lease_duration")
        if type(ttl) is not int or not 0 < ttl <= 300:
            raise DeliveryError("invalid_token_ttl")
        return decode(
            vault.request(f"secret/data/bam/{environment}/runtime", token=token),
            environment,
            names,
            approved,
        )
    finally:
        vault.request("auth/token/revoke-self", token=token, body={})
