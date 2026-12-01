"""Invitation tokens: high entropy, shown once, stored only as a SHA-256 hash (ADR 0048)."""

import hashlib
import hmac
import secrets

TOKEN_BYTES = 32  # token_urlsafe(32) -> 43 URL-safe characters, inside the contract's 32..128


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """SHA-256 hex of the token: what the `invitations` row keeps. The token is a 256-bit random
    value, so an unsalted fast hash is enough and lets the row be found by the hash alone."""
    return hashlib.sha256(token.encode()).hexdigest()


def matches(token: str, token_hash: str) -> bool:
    """Constant-time check that `token` hashes to `token_hash`."""
    return hmac.compare_digest(hash_token(token).encode(), token_hash.encode())


# What an accept compares against when no row was found, so a miss does the same work as a hit.
DUMMY_HASH = hash_token("no-such-invitation")
