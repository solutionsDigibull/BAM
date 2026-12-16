# ruff: noqa: E501
"""Load the approval keyring from the protected runtime secrets (ADR 0051, ADR 0050 decision 7).

The OpenBao delivery publishes the distinct approval key as `otp_hmac_key` (64 hex characters, 32 bytes) into
the protected runtime tmpfs (default `/run/secrets`); the Keycloak login key `login_otp_hmac_key` is a different
secret this service never reads. Rotation is two deploys (see `ApprovalKeyring`): the new key is published as
`otp_hmac_key` with the next version number, and the key it replaces stays readable as `otp_hmac_key_previous`
(version - 1) for one TTL so intents issued under it still verify, then is removed.

Fail closed: a missing, unreadable, group/world-readable, malformed, wrong-length or duplicated key raises
`ApprovalKeysUnavailableError` carrying no detail, and the caller answers 503. Keys are never logged.
"""

import os
import string
from pathlib import Path

from sbam_api.identity.approval_otp import ApprovalKeyring

ACTIVE_FILE = "otp_hmac_key"
PREVIOUS_FILE = "otp_hmac_key_previous"
ENV_DIR = "SBAM_APPROVAL_KEYS_DIR"
ENV_VERSION = "SBAM_APPROVAL_KEY_VERSION"
DEFAULT_DIR = "/run/secrets"
_HEX = set(string.hexdigits)


class ApprovalKeysUnavailableError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("approval keys unavailable")


def _read(path: Path) -> bytes:
    try:
        if path.stat().st_mode & 0o077:
            raise ApprovalKeysUnavailableError  # readable by group/world: refuse, never "fix" silently
        text = path.read_text().strip()
    except OSError:
        raise ApprovalKeysUnavailableError from None
    if len(text) != 64 or not set(text) <= _HEX:
        raise ApprovalKeysUnavailableError
    return bytes.fromhex(text)


def load_keyring(directory: Path, active_version: int) -> ApprovalKeyring:
    if type(active_version) is not int or active_version < 1:
        raise ApprovalKeysUnavailableError
    keys = {active_version: _read(directory / ACTIVE_FILE)}
    previous = directory / PREVIOUS_FILE
    if previous.exists() and active_version > 1:
        keys[active_version - 1] = _read(previous)
    try:
        return ApprovalKeyring(keys, active_version)
    except ValueError:  # duplicate keys across versions, or a malformed version
        raise ApprovalKeysUnavailableError from None


def keyring_from_env(env: dict[str, str] | None = None) -> ApprovalKeyring:
    source = os.environ if env is None else env
    try:
        version = int(source.get(ENV_VERSION, "1"))
    except ValueError:
        raise ApprovalKeysUnavailableError from None
    return load_keyring(Path(source.get(ENV_DIR, DEFAULT_DIR)), version)
