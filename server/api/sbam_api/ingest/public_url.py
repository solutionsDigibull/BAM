"""Where the browser uploads to (DIG-5, #1442).

`POST /projects/{id}/uploads` answers with the tus endpoint the browser sends the bytes to. It comes
from `TUSD_PUBLIC_URL`, which defaults to `http://localhost:1080/files/` for local development. A
hosted stack that forgot to set it handed every tester's browser *its own* localhost: nothing
listens there, and every upload ended "Upload interrupted".

So when the configured address is a loopback default and the browser came from a real site (the web
proxy forwards the host and scheme it was reached on), the endpoint is that site's own path, e.g.
`https://bam-test.example/files/`. The edge proxy routes `/files/` to tusd (see
compose/proxy/Caddyfile). An explicit public `TUSD_PUBLIC_URL` always wins, and a host that is not
a plain host[:port] is never copied into the answer.
"""

import logging
import re
from typing import Final
from urllib.parse import urlsplit

log = logging.getLogger("sbam_api.ingest")

# Not a site a browser can reach: loopback, and the bind-all address a container may report.
LOOPBACK: Final = frozenset(
    {"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"}  # noqa: S104 - compared, never bound
)
# A plain DNS name or IPv4 address, with an optional port: no scheme, path, user info or spaces.
_HOST: Final = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(?::[0-9]{1,5})?$")


def _first(header: str | None) -> str:
    """The first value of a possibly comma-joined forwarded header, trimmed."""
    return (header or "").split(",")[0].strip()


def _hostname(host: str) -> str:
    return host.rsplit(":", 1)[0].lower() if host.count(":") == 1 else host.lower()


def tus_endpoint_for(
    configured: str, forwarded_host: str | None, forwarded_proto: str | None
) -> str:
    """The tus endpoint to hand the browser: `configured`, unless that is a loopback default while
    the browser came from another site, then that site's same path."""
    url = urlsplit(configured)
    if (url.hostname or "").lower() not in LOOPBACK:
        return configured  # a real public address was configured: use it as it is
    host = _first(forwarded_host)
    if not host or not _HOST.fullmatch(host) or _hostname(host) in LOOPBACK:
        return configured  # local development, or a host header we will not echo
    proto = _first(forwarded_proto).lower()
    if proto not in ("http", "https"):
        proto = "https"
    endpoint = f"{proto}://{host}{url.path or '/files/'}"
    log.warning(
        "TUSD_PUBLIC_URL is a localhost default on a hosted site; uploads use the site's own path",
        extra={"tus_endpoint": endpoint},
    )
    return endpoint
