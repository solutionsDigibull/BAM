"""DIG-5 (#1442): uploads failed for every user on the hosted test server, because the API handed
each browser `http://localhost:1080/files/` (the development default of TUSD_PUBLIC_URL). The
endpoint now follows the site the browser came from while only that default is configured."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.ingest.public_url import tus_endpoint_for
from test_uploads import Harness

DEFAULT = "http://localhost:1080/files/"
SITE = "bam-test.137.23.52.171.sslip.io"


@pytest.mark.parametrize(
    ("configured", "host", "proto", "expected"),
    [
        # the bug: a hosted site, only the localhost default configured
        (DEFAULT, SITE, "https", f"https://{SITE}/files/"),
        (DEFAULT, f"{SITE}, proxy.internal", "https, http", f"https://{SITE}/files/"),
        (DEFAULT, "portal.example:8443", "https", "https://portal.example:8443/files/"),
        (DEFAULT, SITE, None, f"https://{SITE}/files/"),  # no scheme forwarded: https
        (DEFAULT, SITE, "javascript", f"https://{SITE}/files/"),  # only http or https
        ("http://127.0.0.1:1080/files/", SITE, "http", f"http://{SITE}/files/"),
        # local development keeps the configured address
        (DEFAULT, "localhost:3000", "http", DEFAULT),
        (DEFAULT, "127.0.0.1:3000", "http", DEFAULT),
        (DEFAULT, "0.0.0.0:3000", "http", DEFAULT),  # a container's bind address
        (DEFAULT, None, None, DEFAULT),
        # a host header that is not a plain host[:port] is never echoed
        (DEFAULT, "evil.example/path", "https", DEFAULT),
        (DEFAULT, "user@evil.example", "https", DEFAULT),
        (DEFAULT, "evil.example:99999999", "https", DEFAULT),
        (DEFAULT, "a b", "https", DEFAULT),
        # an explicit public address always wins
        ("https://uploads.example/files/", SITE, "https", "https://uploads.example/files/"),
    ],
)
def test_dig5_the_endpoint_follows_the_site_only_while_the_default_is_configured(
    configured: str, host: str | None, proto: str | None, expected: str
) -> None:
    assert tus_endpoint_for(configured, host, proto) == expected


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def _upload(h: Harness, **headers: str) -> dict[str, Any]:
    res = h.call(
        "POST",
        f"/projects/{h.project}/uploads",
        h.fde(),
        json=h.files("sample.md"),
        headers=headers,
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def test_dig5_a_browser_on_the_hosted_site_uploads_to_that_site(h: Harness) -> None:
    body = _upload(h, **{"x-forwarded-host": SITE, "x-forwarded-proto": "https"})
    assert body["tus_endpoint"] == f"https://{SITE}/files/"


def test_dig5_local_development_keeps_localhost(h: Harness) -> None:
    assert _upload(h)["tus_endpoint"] == h.client.app.state.settings.tusd_public_url  # type: ignore[attr-defined]
    body = _upload(h, **{"x-forwarded-host": "localhost:3000", "x-forwarded-proto": "http"})
    assert body["tus_endpoint"].startswith("http://localhost:")


def test_dig5_a_configured_public_address_is_used_as_it_is(h: Harness) -> None:
    h.client.app.state.settings.tusd_public_url = "https://uploads.example/files/"  # type: ignore[attr-defined]
    body = _upload(h, **{"x-forwarded-host": SITE, "x-forwarded-proto": "https"})
    assert body["tus_endpoint"] == "https://uploads.example/files/"
