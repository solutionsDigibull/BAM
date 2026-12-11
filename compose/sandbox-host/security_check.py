#!/usr/bin/env python3
"""Live security checks against the shared CubeSandbox gateway. Run on the host (it adds and revokes a
throw-away principal with cube_keys.py). Exit 0 only if every check holds; nothing here prints a token.

Environment: CUBE_GW_HOST (tailnet address), CUBE_GW_API_PORT/CUBE_GW_PROXY_PORT (23000/23080),
CUBE_TEMPLATE_ALIAS, token files CUBE_TOKEN_DEV_A, CUBE_TOKEN_DEV_B, CUBE_TOKEN_BAM, CUBE_TOKEN_ADMIN.
"""

from __future__ import annotations

import concurrent.futures as cf
import http.client
import json
import os
import socket
import subprocess
import sys
import warnings

import cubesandbox as cs

warnings.filterwarnings("ignore")
HOST = os.environ["CUBE_GW_HOST"]
API = int(os.environ.get("CUBE_GW_API_PORT", "23000"))
PROXY = int(os.environ.get("CUBE_GW_PROXY_PORT", "23080"))
ALIAS = os.environ["CUBE_TEMPLATE_ALIAS"]
KEYS_TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cube_keys.py")


def tok(name: str) -> str:
    return open(os.environ[f"CUBE_TOKEN_{name}"], encoding="utf-8").read().strip()


def http_call(port: int, method: str, path: str, token: str | None = None, body: object = None,
              headers: dict[str, str] | None = None) -> int:
    conn = http.client.HTTPConnection(HOST, port, timeout=15)
    h = dict(headers or {})
    if token:
        h.setdefault("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=data, headers=h)
        return conn.getresponse().status
    finally:
        conn.close()


def cfg(token: str) -> cs.Config:
    return cs.Config(api_url=f"http://{HOST}:{API}", api_key=token, proxy_node_ip=HOST, proxy_port=PROXY)


RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    a, b, bam, admin = tok("DEV_A"), tok("DEV_B"), tok("BAM"), tok("ADMIN")

    # --- authentication -------------------------------------------------------------------------
    check("no credential: 401 on both planes",
          http_call(API, "GET", "/sandboxes") == 401 and http_call(PROXY, "GET", "/") == 401)
    check("garbage and truncated tokens: 401",
          all(http_call(API, "GET", "/sandboxes", t) == 401 for t in ("x", a[:-1], a + "x", "Bearer", "cbk_" + "A" * 43)))
    check("a token in the wrong scheme is not accepted",
          http_call(API, "GET", "/sandboxes", headers={"Authorization": f"Basic {a}"}) == 401)
    check("admin-only paths refuse a developer and the service principal",
          all(http_call(API, "GET", p, t) == 403 for t in (a, bam) for p in ("/templates", "/nodes", "/health/x")))

    # --- ownership ------------------------------------------------------------------------------
    box = cs.Sandbox.create(ALIAS, timeout=120, config=cfg(a))
    sid = box.sandbox_id
    try:
        check("another developer gets 404 (not 403) for GET/DELETE/pause on a sandbox",
              all(http_call(API, m, f"/sandboxes/{sid}{s}", b) == 404 for m, s in
                  (("GET", ""), ("DELETE", ""), ("POST", "/pause"), ("POST", "/timeout"))))
        check("the BAM service principal cannot touch a developer's sandbox either",
              http_call(API, "DELETE", f"/sandboxes/{sid}", bam) == 404)
        check("another developer's list does not show it",
              sid not in json.dumps(json.loads(_get(API, "/sandboxes", b))))
        check("data plane: another developer's token cannot reach the sandbox (Host spoof)",
              http_call(PROXY, "GET", "/", b, headers={"Host": f"49983-{sid}.cube.app"}) == 404)
        check("data plane: an unknown sandbox id is 404, not a proxy error",
              http_call(PROXY, "GET", "/", a, headers={"Host": "49983-" + "0" * 32 + ".cube.app"}) == 404)
        # --- the owner cannot widen its own sandbox -------------------------------------------------
        for p in ("/network", "/fork", "/snapshots", "/rollback"):
            check(f"developer cannot call {p} on its own sandbox",
                  http_call(API, "PUT" if p == "/network" else "POST", f"/sandboxes/{sid}{p}", a, {"allowInternetAccess": True}) == 403)
        for spelling in ("/%6eetwork", "/./network", "//network", "/network;x", "/..%2fnetwork", "\\network"):
            check(f"path spelling {spelling!r} does not reach /network",
                  http_call(API, "PUT", f"/sandboxes/{sid}{spelling}", a, {"allowInternetAccess": True}) in (400, 403, 404))
        r = box.commands.run("python -c \"import socket;socket.create_connection(('1.1.1.1',443),3)\"", user="sbam", timeout=20)
        check("the developer sandbox still has no internet after those attempts", r.exit_code != 0)
    finally:
        box.kill()

    # --- create-time policy ---------------------------------------------------------------------
    for label, body in (
        ("internet flag", {"allow_internet_access": True}),
        ("network allow-list", {"network": {"allow_out": ["1.1.1.1/32"]}}),
    ):
        x = cs.Sandbox.create(ALIAS, timeout=30, config=cfg(a), **body)
        try:
            r = x.commands.run("python -c \"import socket;socket.create_connection(('1.1.1.1',443),3)\"", user="sbam", timeout=20)
            check(f"developer asking for {label}: still no internet", r.exit_code != 0)
        finally:
            x.kill()
    for cidr in ("10.0.0.0/8", "172.20.3.1/32", "100.114.192.63/32", "169.254.169.254/32", "0.0.0.0/0"):
        try:
            y = cs.Sandbox.create(ALIAS, timeout=30, network={"allow_out": [cidr]}, config=cfg(bam))
            y.kill()
            check(f"BAM allow_out {cidr} is refused", False)
        except Exception as exc:
            check(f"BAM allow_out {cidr} is refused", "private or host range" in str(exc) or "400" in str(exc))

    # --- quota bypass ---------------------------------------------------------------------------
    def make(_: int) -> str | None:
        try:
            return cs.Sandbox.create(ALIAS, timeout=60, config=cfg(a)).sandbox_id
        except Exception:
            return None

    with cf.ThreadPoolExecutor(12) as pool:
        made = [m for m in pool.map(make, range(12)) if m]
    try:
        check("12 parallel creates by one developer admit exactly its quota (2)", len(made) == 2, f"admitted {len(made)}")
    finally:
        for m in made:
            cs.Sandbox.connect(m, config=cfg(a)).kill()
    spoof = cs.Sandbox.create(ALIAS, timeout=30, metadata={"sbam_owner": "bam-worker"}, config=cfg(a))
    try:
        listed = json.loads(_get(API, "/sandboxes", bam))
        check("a spoofed owner tag in metadata does not hand the sandbox to BAM",
              spoof.sandbox_id not in json.dumps(listed))
    finally:
        spoof.kill()

    # --- rotation and revocation, live -----------------------------------------------------------
    keys = os.environ.get("CUBE_GW_KEYS", "/srv/data/cubesandbox/secrets/keys.json")
    name = "sec-check-" + os.urandom(3).hex()
    token = subprocess.run([sys.executable, KEYS_TOOL, "--keys", keys, "add", name, "developer"],
                           capture_output=True, text=True, check=True).stdout.strip()
    works = http_call(API, "GET", "/sandboxes", token) == 200
    subprocess.run([sys.executable, KEYS_TOOL, "--keys", keys, "revoke", name], capture_output=True, check=True)
    check("a new token works at once, with no gateway restart", works)
    check("a revoked token stops working at once, with no gateway restart",
          http_call(API, "GET", "/sandboxes", token) == 401)

    # --- exposure -------------------------------------------------------------------------------
    for port, what in ((13000, "CubeAPI"), (28080, "CubeProxy"), (12088, "web UI"), (11443, "TLS proxy"), (10022, "guest ssh")):
        s = socket.socket()
        s.settimeout(3)
        try:
            s.connect((HOST, port))
            check(f"upstream {what} :{port} is not reachable on the tailnet address", False)
        except OSError:
            check(f"upstream {what} :{port} is not reachable on the tailnet address", True)
        finally:
            s.close()

    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks held" + (f"; FAILED: {failed}" if failed else ""))
    return 1 if failed else 0


def _get(port: int, path: str, token: str) -> str:
    conn = http.client.HTTPConnection(HOST, port, timeout=15)
    conn.request("GET", path, headers={"Authorization": f"Bearer {token}"})
    return conn.getresponse().read().decode()


if __name__ == "__main__":
    sys.exit(main())
