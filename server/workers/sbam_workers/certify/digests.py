"""Digest helpers shared by the certify steps."""


def bare_digest(value: str) -> str:
    """The hex part of a `sha256:<hex>` digest; a value without the prefix is returned as is."""
    return value.removeprefix("sha256:")
