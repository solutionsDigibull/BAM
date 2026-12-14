"""`bare_digest` replaced four identical private `_digest` copies in the certify steps."""

import pytest
from sbam_workers.certify.digests import bare_digest


@pytest.mark.parametrize(
    ("value", "bare"),
    [
        ("sha256:abc123", "abc123"),
        ("abc123", "abc123"),
        ("", ""),
        ("sha256:sha256:ab", "sha256:ab"),
    ],
)
def test_bare_digest_strips_one_sha256_prefix(value: str, bare: str) -> None:
    assert bare_digest(value) == bare
