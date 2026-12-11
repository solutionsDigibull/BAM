#!/usr/bin/env python3
"""CubeSandbox access gateway: the only network entry to the shared CubeSandbox host.

Upstream CubeSandbox has no tenancy: CubeAPI accepts any request when AUTH_CALLBACK_URL is unset, and
CubeProxy routes any `<port>-<sandboxID>.<domain>` host to its sandbox. Both are kept on loopback. This
gateway sits in front of them and adds, for every caller:

  * authentication: `Authorization: Bearer <token>` or `X-API-Key` (both are used by the SDKs); only the
    SHA-256 of each token is stored, in the keys file;
  * ownership: every sandbox is recorded with its owner in a ledger when it is created. Another caller's
    sandbox answers 404, never 403 (golden rule: cross-tenant access is invisible);
  * quotas: live sandboxes per principal and in total, plus caps on TTL, vCPU and memory;
  * request policy: developers cannot set network rules, host volume mounts, internet access, fork or
    snapshot. The owner tag is written by the gateway, so a caller cannot choose another owner;
  * reconciliation: sandboxes that expired or vanished are removed from the ledger, and sandboxes that
    carry no owner tag and have outlived a grace period are killed (no ownerless capacity).

Stdlib only: it runs on the host, outside the SBAM image. Tokens, envd tokens and request bodies are never
logged; the access log has the principal, method, path and status only.

Environment (all have safe defaults, see ops/cubesandbox/cubesandbox.env.example):
  CUBE_GW_KEYS, CUBE_GW_DB, CUBE_GW_API_UPSTREAM, CUBE_GW_PROXY_UPSTREAM, CUBE_GW_API_LISTEN,
  CUBE_GW_PROXY_LISTEN, CUBE_SANDBOX_DOMAIN, CUBE_GW_MAX_LIVE_TOTAL, CUBE_GW_MAX_LIVE_SHARED,
  CUBE_GW_ALLOWED_PRIVATE, CUBE_GW_RECONCILE_GRACE_S
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import http.server
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

OWNER_KEY = "sbam_owner"
HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)
SANDBOX_HOST_RE = re.compile(r"^(\d{1,5})-([0-9A-Za-z-]{6,64})\.(.+)$")
SANDBOX_PATH_RE = re.compile(r"^/sandboxes/([0-9A-Za-z-]{6,64})(/.*)?$")
MAX_BODY_BYTES = 1 << 20
CHUNK = 64 * 1024
IP_FREEBIND = getattr(
    socket, "IP_FREEBIND", 15
)  # Linux: bind before the tailnet address exists
NETWORK_KEYS = {"allowOut", "allow_out", "denyOut", "deny_out"}
MAX_CIDRS = 32
# Everything an allow-list must never open for a non-admin principal: the host, its LAN, the tailnet, Docker
# bridges, link-local/metadata and the sandbox pool itself. Public ranges only; an operator lists the few
# private exceptions it needs (e.g. a mock API on the BAM bridge) in CUBE_GW_ALLOWED_PRIVATE.
PRIVATE_NETS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "224.0.0.0/3",
    )
)
DEVELOPER_FORBIDDEN_SUBPATHS = ("/network", "/fork", "/snapshots", "/rollback")
ROLES = ("developer", "service", "admin")


@dataclass(frozen=True)
class Principal:
    name: str
    role: str
    max_live: int
    max_ttl_s: int
    default_ttl_s: int
    max_cpu: int
    max_memory_mb: int


def load_keys(path: str) -> dict[str, Principal]:
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    out: dict[str, Principal] = {}
    for name, p in raw.get("principals", {}).items():
        if p.get("role") not in ROLES:
            raise ValueError(f"principal {name!r}: unknown role")
        out[name] = Principal(
            name=name,
            role=p["role"],
            max_live=int(p.get("max_live", 2)),
            max_ttl_s=int(p.get("max_ttl_s", 900)),
            default_ttl_s=int(p.get("default_ttl_s", 300)),
            max_cpu=int(p.get("max_cpu", 1)),
            max_memory_mb=int(p.get("max_memory_mb", 1024)),
        )
    return out


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Keyring:
    """Maps SHA-256 digests of tokens to principals. Built from the keys file, which holds digests only."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._digests: dict[str, tuple[str, str]] = {}
        self._principals: dict[str, Principal] = {}
        self._stamp: tuple[float, int] | None = None
        self._lock = threading.Lock()
        self.reload()

    def reload(self) -> None:
        with open(self._path, encoding="utf-8") as fh:
            raw = json.load(fh)
        digests: dict[str, tuple[str, str]] = {}
        principals: dict[str, Principal] = {}
        for name, p in raw.get("principals", {}).items():
            digests[p["sha256"]] = (name, p["role"])
        principals = load_keys(self._path)
        self._digests, self._principals = digests, principals
        st = os.stat(self._path)
        self._stamp = (st.st_mtime, st.st_ino)

    def _refresh(self) -> None:
        """Pick up `cube_keys.py add/revoke` without a restart: the keys file is replaced atomically, so a
        changed (mtime, inode) means a new set. A file that cannot be read keeps the last good set."""
        try:
            st = os.stat(self._path)
            if (st.st_mtime, st.st_ino) == self._stamp:
                return
            with self._lock:
                self.reload()
        except (OSError, ValueError, KeyError):
            return

    def service_names(self) -> tuple[str, ...]:
        return tuple(n for n, p in self._principals.items() if p.role == "service")

    def authenticate(self, token: str) -> Principal | None:
        if not token:
            return None
        self._refresh()
        digest = token_digest(token)
        for stored, (name, _role) in self._digests.items():
            if hmac.compare_digest(stored, digest):
                return self._principals[name]
        return None


class Ledger:
    """Who owns which sandbox. The owner is the gateway's own record; the upstream tag is only a cross-check."""

    def __init__(self, path: str) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS sandboxes (id TEXT PRIMARY KEY, owner TEXT NOT NULL, "
            "created_at REAL NOT NULL, expires_at REAL NOT NULL, deleted_at REAL)"
        )

    def add(self, sid: str, owner: str, now: float, expires_at: float) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO sandboxes (id, owner, created_at, expires_at, deleted_at) "
                "VALUES (?, ?, ?, ?, NULL)",
                (sid, owner, now, expires_at),
            )

    def reserve(
        self,
        owner: str,
        now: float,
        max_live: int,
        max_total: int,
        hold_s: float,
        *,
        shared_cap: int | None = None,
        reserved_owners: tuple[str, ...] = (),
    ) -> str | None:
        """Check both quotas and take a slot in one step, so concurrent creates cannot all pass the check.
        Returns a reservation id, or None when a quota is full. The slot is held `hold_s` seconds.
        """
        import uuid

        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*), SUM(owner = ?) FROM sandboxes WHERE deleted_at IS NULL AND expires_at > ?",
                (owner, now),
            ).fetchone()
            total, mine = int(row[0] or 0), int(row[1] or 0)
            if mine >= max_live:
                return None if total < max_total else "total"
            if total >= max_total:
                return "total"
            if shared_cap is not None and owner not in reserved_owners:
                # Everyone but the service principals shares `shared_cap` slots: the rest is BAM's, always.
                marks = ",".join("?" * len(reserved_owners)) or "NULL"
                pool = self._db.execute(
                    "SELECT COUNT(*) FROM sandboxes WHERE deleted_at IS NULL AND expires_at > ? "
                    f"AND owner NOT IN ({marks})",
                    (now, *reserved_owners),
                ).fetchone()[0]
                if pool >= shared_cap:
                    return "total"
            rid = f"pending-{uuid.uuid4().hex}"
            self._db.execute(
                "INSERT INTO sandboxes (id, owner, created_at, expires_at, deleted_at) VALUES (?, ?, ?, ?, NULL)",
                (rid, owner, now, now + hold_s),
            )
            return rid

    def confirm(self, rid: str, sid: str, expires_at: float) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE sandboxes SET id = ?, expires_at = ? WHERE id = ?",
                (sid, expires_at, rid),
            )

    def release(self, rid: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM sandboxes WHERE id = ?", (rid,))

    def owner_of(self, sid: str) -> str | None:
        with self._lock:
            row = self._db.execute(
                "SELECT owner FROM sandboxes WHERE id = ? AND deleted_at IS NULL",
                (sid,),
            ).fetchone()
        return row[0] if row else None

    def live_count(self, owner: str, now: float) -> int:
        with self._lock:
            return int(
                self._db.execute(
                    "SELECT COUNT(*) FROM sandboxes WHERE owner = ? AND deleted_at IS NULL AND expires_at > ?",
                    (owner, now),
                ).fetchone()[0]
            )

    def live_total(self, now: float) -> int:
        with self._lock:
            return int(
                self._db.execute(
                    "SELECT COUNT(*) FROM sandboxes WHERE deleted_at IS NULL AND expires_at > ?",
                    (now,),
                ).fetchone()[0]
            )

    def mark_deleted(self, sid: str, now: float) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE sandboxes SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                (now, sid),
            )

    def live_rows(self) -> list[tuple[str, str, float]]:
        with self._lock:
            return list(
                self._db.execute(
                    "SELECT id, owner, expires_at FROM sandboxes WHERE deleted_at IS NULL"
                ).fetchall()
            )


class Upstream:
    def __init__(self, hostport: str) -> None:
        self.host, _, port = hostport.partition(":")
        self.port = int(port)

    def request(
        self,
        method: str,
        path: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: float = 60.0,
    ) -> http.client.HTTPResponse:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        resp._gateway_conn = (
            conn  # keep the connection alive until the response is consumed
        )
        return resp


def forward_headers(incoming: dict[str, str], host: str | None) -> dict[str, str]:
    """Headers for the upstream request. Our own credential never goes upstream, but an `Authorization:
    Basic` header does: envd takes the run-as user from it, and dropping it runs the command as root."""
    out: dict[str, str] = {}
    for k, v in incoming.items():
        lk = k.lower()
        if lk in HOP_BY_HOP or lk in ("host", "content-length", "x-api-key"):
            continue
        if lk == "authorization" and not v.lower().startswith("basic "):
            continue
        out[k] = v
    if host is not None:
        out["Host"] = host
    return out


def parse_networks(values: Any, label: str) -> list[ipaddress.IPv4Network]:
    if not isinstance(values, list) or len(values) > MAX_CIDRS:
        raise ValueError(f"{label} must be a list of at most {MAX_CIDRS} CIDRs")
    nets = []
    for v in values:
        try:
            net = ipaddress.ip_network(str(v), strict=False)
        except ValueError as exc:
            raise ValueError(f"{label}: {v!r} is not a CIDR") from exc
        if net.version != 4:
            raise ValueError(f"{label}: only IPv4 CIDRs are supported")
        nets.append(net)
    return nets  # type: ignore[return-value]


def sanitize_network(
    net: Any, principal: Principal, allowed_private: tuple[Any, ...] = ()
) -> dict[str, Any]:
    """Egress policy a non-admin principal may set: CIDR allow/deny lists only, public ranges only.
    L7 `rules`, `maskRequestHost` and `allowPublicTraffic` are admin-only; a private/host range is refused
    unless it lies inside an operator-listed exception."""
    if principal.role == "admin":
        return dict(net or {})
    if net in (None, {}):
        return {}
    if not isinstance(net, dict):
        raise ValueError("network must be an object")
    extra = set(net) - NETWORK_KEYS
    if extra:
        raise ValueError(f"network field(s) not allowed: {', '.join(sorted(extra))}")
    out: dict[str, Any] = {}
    for key in NETWORK_KEYS & set(net):
        nets = parse_networks(net[key], key)
        if key.lower().startswith("allow"):
            for n in nets:
                bad = any(n.overlaps(b) for b in PRIVATE_NETS)
                if bad and not any(n.subnet_of(a) for a in allowed_private):
                    raise ValueError(f"{key}: {n} reaches a private or host range")
        out[key] = [str(n) for n in nets]
    return out


def rewrite_create(
    obj: dict[str, Any], principal: Principal, allowed_private: tuple[Any, ...] = ()
) -> dict[str, Any]:
    """Apply the request policy to a create body. Returns a new object; raises ValueError on a bad shape."""
    body = dict(obj)
    if principal.role == "developer":
        body.pop("network", None)
        body.pop("volumeMounts", None)
    elif "network" in body:
        body["network"] = sanitize_network(body["network"], principal, allowed_private)
    body["allow_internet_access"] = False
    ttl = body.get("timeout")
    ttl = principal.default_ttl_s if ttl in (None, "") else int(ttl)
    body["timeout"] = max(1, min(ttl, principal.max_ttl_s))
    body["cpu"] = max(1, min(int(body.get("cpu", 1) or 1), principal.max_cpu))
    body["memory"] = max(
        256, min(int(body.get("memory", 1024) or 1024), principal.max_memory_mb)
    )
    metadata = body.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be an object")
    metadata = {str(k): str(v) for k, v in metadata.items() if k != OWNER_KEY}
    metadata[OWNER_KEY] = (
        principal.name
    )  # always the gateway's own choice, never the caller's
    body["metadata"] = metadata
    return body


class Gateway:
    def __init__(
        self,
        *,
        keyring: Keyring,
        ledger: Ledger,
        api: Upstream,
        proxy: Upstream,
        domain: str,
        max_live_total: int,
        allowed_private: tuple[Any, ...] = (),
        max_live_shared: int | None = None,
    ) -> None:
        self.keyring = keyring
        self.ledger = ledger
        self.api = api
        self.proxy = proxy
        self.domain = domain
        self.max_live_total = max_live_total
        self.allowed_private = allowed_private
        self.max_live_shared = max_live_shared


_COUNTS: dict[tuple[str, str], int] = {}
_COUNTS_LOCK = threading.Lock()
_STARTED = time.time()


def render_metrics(gateway: Gateway, now: float) -> str:
    """Prometheus text exposition: capacity, live sandboxes per owner and request counts by status class."""
    rows = [r for r in gateway.ledger.live_rows() if r[2] > now]
    per_owner: dict[str, int] = {}
    for _sid, owner, _exp in rows:
        per_owner[owner] = per_owner.get(owner, 0) + 1
    out = [
        "# HELP cube_gateway_up 1 while the gateway answers.",
        "# TYPE cube_gateway_up gauge",
        "cube_gateway_up 1",
        "# TYPE cube_gateway_uptime_seconds gauge",
        f"cube_gateway_uptime_seconds {now - _STARTED:.0f}",
        "# TYPE cube_gateway_capacity_total gauge",
        f"cube_gateway_capacity_total {gateway.max_live_total}",
        "# TYPE cube_gateway_capacity_shared gauge",
        f"cube_gateway_capacity_shared {gateway.max_live_shared if gateway.max_live_shared is not None else -1}",
        "# TYPE cube_gateway_sandboxes_live gauge",
        f"cube_gateway_sandboxes_live {len(rows)}",
    ]
    for owner, n in sorted(per_owner.items()):
        out.append(f'cube_gateway_sandboxes_live_by_owner{{owner="{owner}"}} {n}')
    out.append("# TYPE cube_gateway_requests_total counter")
    with _COUNTS_LOCK:
        for (plane, klass), n in sorted(_COUNTS.items()):
            out.append(f'cube_gateway_requests_total{{plane="{plane}",status="{klass}"}} {n}')
    return "\n".join(out) + "\n"


def _log(principal: str, method: str, path: str, status: int, started: float) -> None:
    with _COUNTS_LOCK:
        plane = "data" if path.startswith("/data/") else "api"
        key = (plane, f"{status // 100}xx")
        _COUNTS[key] = _COUNTS.get(key, 0) + 1
    line = {
        "ts": round(time.time(), 3),
        "principal": principal,
        "method": method,
        "path": path.split("?", 1)[0],
        "status": status,
        "ms": round((time.monotonic() - started) * 1000, 1),
    }
    print(json.dumps(line, separators=(",", ":")), file=sys.stderr, flush=True)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = (
        "HTTP/1.0"  # one request per connection: simple, and streaming ends at close
    )
    server_version = "cube-gateway"
    gateway: Gateway
    mode: str  # "api" or "proxy"

    def log_message(
        self, fmt: str, *args: Any
    ) -> None:  # the access log is _log, not BaseHTTPRequestHandler
        return

    # ---- entry -------------------------------------------------------------------------------------
    def do_GET(self) -> None:
        self._dispatch()

    do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_GET

    def _dispatch(self) -> None:
        started = time.monotonic()
        principal = self._authenticate()
        if principal is None:
            return self._send_json(401, {"message": "unauthorized"}, "-", started)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            return self._send_json(
                413, {"message": "body too large"}, principal.name, started
            )
        body = self.rfile.read(length) if length else b""
        try:
            if self.mode == "api":
                self._api(principal, body, started)
            else:
                self._proxy(principal, body, started)
        except ValueError as exc:
            self._send_json(400, {"message": str(exc)}, principal.name, started)
        except (OSError, http.client.HTTPException) as exc:
            _log(principal.name, self.command, self.path, 502, started)
            self._send_json(
                502,
                {"message": f"upstream unavailable: {type(exc).__name__}"},
                principal.name,
                started,
                log=False,
            )

    def _authenticate(self) -> Principal | None:
        auth = self.headers.get("Authorization", "")
        token = (
            auth[len("Bearer ") :].strip()
            if auth.startswith("Bearer ")
            else self.headers.get("X-API-Key", "")
        )
        return self.gateway.keyring.authenticate(token)

    # ---- control plane -----------------------------------------------------------------------------
    def _api(self, p: Principal, body: bytes, started: float) -> None:
        gw = self.gateway
        path = self.path.split("?", 1)[0]  # forwarded as the caller sent it, including any query
        if p.role != "admin" and (
            "%" in path or ";" in path or "//" in path or "/." in path or "\\" in path
        ):
            # Routing here is on the raw path; refuse every spelling the upstream could decode differently.
            return self._send_json(400, {"message": "malformed path"}, p.name, started)
        route = path[3:] if path.startswith("/v2/") else path  # /v2/sandboxes... follows the v1 policy
        now = time.time()
        if route == "/metrics" and self.command == "GET" and p.role == "admin":
            body = render_metrics(gw, now).encode()
            return self._relay_buffered_raw(200, body, "text/plain; version=0.0.4", p.name, started)
        if route == "/sandboxes" and self.command == "POST":
            try:
                obj = json.loads(body or b"{}")
            except json.JSONDecodeError as exc:
                raise ValueError("body is not JSON") from exc
            if not isinstance(obj, dict):
                raise ValueError("body must be an object")
            new_body = json.dumps(
                rewrite_create(obj, p, gw.allowed_private), separators=(",", ":")
            ).encode()
            ttl = json.loads(new_body)["timeout"]
            rid = gw.ledger.reserve(
                p.name,
                now,
                p.max_live,
                gw.max_live_total,
                hold_s=ttl + 120,
                shared_cap=gw.max_live_shared,
                reserved_owners=gw.keyring.service_names(),
            )
            if rid is None:
                return self._send_json(
                    429, {"message": "live sandbox quota reached"}, p.name, started
                )
            if rid == "total":
                return self._send_json(
                    429, {"message": "cluster capacity reached"}, p.name, started
                )
            try:
                resp = gw.api.request("POST", path, self._fwd(None), new_body)
                data = resp.read()
            except BaseException:
                gw.ledger.release(rid)
                raise
            sid = None
            if 200 <= resp.status < 300:
                try:
                    sid = str(json.loads(data)["sandboxID"])
                except (KeyError, TypeError, ValueError):
                    self._best_effort_kill(data)
                    gw.ledger.release(rid)
                    return self._send_json(
                        502,
                        {"message": "sandbox created but could not be recorded"},
                        p.name,
                        started,
                    )
            if sid is None:
                gw.ledger.release(rid)  # the host refused: the slot goes back
            else:
                gw.ledger.confirm(rid, sid, now + ttl)
            return self._relay_buffered(resp, data, p.name, started)
        if route == "/sandboxes" and self.command == "GET":
            resp = gw.api.request("GET", self.path, self._fwd(None), None)
            data = resp.read()
            if resp.status == 200 and p.role != "admin":
                data = self._filter_list(data, p.name)
            return self._relay_buffered(resp, data, p.name, started)
        m = SANDBOX_PATH_RE.match(route)
        if m:
            sid, rest = m.group(1), m.group(2) or ""
            owner = gw.ledger.owner_of(sid)
            if p.role != "admin" and owner != p.name:
                return self._send_json(
                    404, {"message": "sandbox not found"}, p.name, started
                )
            if p.role == "developer" and rest.startswith(DEVELOPER_FORBIDDEN_SUBPATHS):
                return self._send_json(
                    403, {"message": "not allowed for this principal"}, p.name, started
                )
            if rest.startswith("/network") and p.role != "admin":
                try:
                    body = self._sanitize_network_update(body, p)
                except ValueError as exc:
                    return self._send_json(400, {"message": str(exc)}, p.name, started)
            resp = gw.api.request(self.command, self.path, self._fwd(None), body or None)
            if self.command == "DELETE" and resp.status in (200, 204, 404):
                gw.ledger.mark_deleted(sid, now)
            return self._relay_stream(resp, p.name, started)
        if p.role != "admin":
            return self._send_json(
                403, {"message": "not allowed for this principal"}, p.name, started
            )
        resp = gw.api.request(self.command, self.path, self._fwd(None), body or None)
        return self._relay_stream(resp, p.name, started)

    def _relay_buffered_raw(
        self, status: int, body: bytes, ctype: str, who: str, started: float
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        _log(who, self.command, self.path, status, started)

    def _sanitize_network_update(self, body: bytes, p: Principal) -> bytes:
        try:
            obj = json.loads(body or b"{}")
        except json.JSONDecodeError as exc:
            raise ValueError("body is not JSON") from exc
        if not isinstance(obj, dict):
            raise ValueError("body must be an object")
        obj.pop("allowInternetAccess", None)
        clean = sanitize_network(obj, p, self.gateway.allowed_private)
        clean["allowInternetAccess"] = False
        return json.dumps(clean, separators=(",", ":")).encode()

    def _filter_list(self, data: bytes, owner: str) -> bytes:
        try:
            items = json.loads(data)
        except json.JSONDecodeError:
            return b"[]"
        if not isinstance(items, list):
            return b"[]"
        mine = [
            i
            for i in items
            if isinstance(i, dict)
            and self.gateway.ledger.owner_of(str(i.get("sandboxID", ""))) == owner
        ]
        return json.dumps(mine, separators=(",", ":")).encode()

    def _best_effort_kill(self, created_body: bytes) -> None:
        try:
            sid = str(json.loads(created_body)["sandboxID"])
            self.gateway.api.request("DELETE", f"/sandboxes/{sid}", {}, None).read()
        except (KeyError, TypeError, ValueError, OSError, http.client.HTTPException):
            pass

    # ---- data plane --------------------------------------------------------------------------------
    def _proxy(self, p: Principal, body: bytes, started: float) -> None:
        host = (self.headers.get("Host") or "").split(":", 1)[0]
        m = SANDBOX_HOST_RE.match(host)
        if not m or m.group(3) != self.gateway.domain:
            return self._send_json(
                404, {"message": "sandbox not found"}, p.name, started
            )
        sid = m.group(2)
        if p.role != "admin" and self.gateway.ledger.owner_of(sid) != p.name:
            return self._send_json(
                404, {"message": "sandbox not found"}, p.name, started
            )
        resp = self.gateway.proxy.request(
            self.command,
            self.path,
            self._fwd(self.headers.get("Host")),
            body or None,
            timeout=600.0,
        )
        return self._relay_stream(resp, p.name, started)

    # ---- helpers -----------------------------------------------------------------------------------
    def _fwd(self, host: str | None) -> dict[str, str]:
        headers = forward_headers({k: v for k, v in self.headers.items()}, host)
        headers.pop("Accept-Encoding", None)
        return headers

    def _relay_buffered(
        self,
        resp: http.client.HTTPResponse,
        data: bytes,
        principal: str,
        started: float,
    ) -> None:
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in HOP_BY_HOP and k.lower() != "content-length":
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        resp._gateway_conn.close()
        _log(principal, self.command, self.path, resp.status, started)

    def _relay_stream(
        self, resp: http.client.HTTPResponse, principal: str, started: float
    ) -> None:
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in HOP_BY_HOP and k.lower() != "content-length":
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            while True:
                chunk = (
                    resp.read1(CHUNK) if hasattr(resp, "read1") else resp.read(CHUNK)
                )
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        finally:
            resp._gateway_conn.close()
        _log(principal, self.command, self.path, resp.status, started)

    def _send_json(
        self,
        status: int,
        obj: dict[str, Any],
        principal: str,
        started: float,
        log: bool = True,
    ) -> None:
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        if log:
            _log(principal, self.command, self.path, status, started)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128  # the default of 5 drops connections under concurrent clients

    def server_bind(self) -> None:
        try:
            self.socket.setsockopt(socket.SOL_IP, IP_FREEBIND, 1)
        except OSError:
            pass
        super().server_bind()


def make_servers(
    gw: Gateway, api_listen: list[str], proxy_listen: list[str]
) -> list[Server]:
    def handler_for(mode: str) -> type[Handler]:
        return type(f"{mode.title()}Handler", (Handler,), {"gateway": gw, "mode": mode})

    servers: list[Server] = []
    for mode, listen in (("api", api_listen), ("proxy", proxy_listen)):
        for addr in listen:
            host, _, port = addr.rpartition(":")
            servers.append(Server((host, int(port)), handler_for(mode)))
    return servers


def reconcile(gw: Gateway, grace_s: float, now: float | None = None) -> dict[str, int]:
    """Bring the ledger and the upstream into line. Returns counts for the log."""
    now = time.time() if now is None else now
    counts = {"marked_gone": 0, "expired_killed": 0, "unowned_killed": 0}
    resp = gw.api.request("GET", "/sandboxes", {}, None)
    if resp.status != 200:
        raise OSError(f"CubeAPI list returned {resp.status}")
    live = {
        str(i["sandboxID"]): i for i in json.loads(resp.read()) if isinstance(i, dict)
    }
    resp._gateway_conn.close()
    handled: set[str] = (
        set()
    )  # ids dealt with above: the snapshot in `live` still lists them
    for sid, owner, expires_at in gw.ledger.live_rows():
        handled.add(sid)
        if sid.startswith(
            "pending-"
        ):  # a create in flight: only its own hold timing may release it
            if expires_at < now:
                gw.ledger.mark_deleted(sid, now)
            continue
        if sid not in live:
            gw.ledger.mark_deleted(sid, now)
            counts["marked_gone"] += 1
        elif expires_at + grace_s < now:
            gw.api.request("DELETE", f"/sandboxes/{sid}", {}, None).read()
            gw.ledger.mark_deleted(sid, now)
            counts["expired_killed"] += 1
    for sid, item in live.items():
        if sid in handled:
            continue
        started = str(item.get("startedAt") or "")
        if _is_older_than(started, now, grace_s):
            gw.api.request("DELETE", f"/sandboxes/{sid}", {}, None).read()
            counts["unowned_killed"] += 1
    return counts


def _is_older_than(iso: str, now: float, seconds: float) -> bool:
    from datetime import datetime

    try:
        ts = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return (
            True  # cannot tell its age: treat as old, so it cannot pin capacity forever
        )
    return ts + seconds < now


def _env_list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


def build_from_env() -> Gateway:
    return Gateway(
        keyring=Keyring(
            os.environ.get("CUBE_GW_KEYS", "/srv/data/cubesandbox/secrets/keys.json")
        ),
        ledger=Ledger(
            os.environ.get("CUBE_GW_DB", "/srv/data/cubesandbox/state/gateway.db")
        ),
        api=Upstream(os.environ.get("CUBE_GW_API_UPSTREAM", "127.0.0.1:13000")),
        proxy=Upstream(os.environ.get("CUBE_GW_PROXY_UPSTREAM", "127.0.0.1:28080")),
        domain=os.environ.get("CUBE_SANDBOX_DOMAIN", "cube.app"),
        max_live_total=int(os.environ.get("CUBE_GW_MAX_LIVE_TOTAL", "8")),
        max_live_shared=int(os.environ["CUBE_GW_MAX_LIVE_SHARED"])
        if os.environ.get("CUBE_GW_MAX_LIVE_SHARED")
        else None,
        allowed_private=tuple(
            ipaddress.ip_network(c.strip(), strict=False)
            for c in os.environ.get("CUBE_GW_ALLOWED_PRIVATE", "").split(",")
            if c.strip()
        ),
    )


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "serve"
    gw = build_from_env()
    if cmd == "reconcile":
        grace = float(os.environ.get("CUBE_GW_RECONCILE_GRACE_S", "120"))
        print(json.dumps({"reconcile": reconcile(gw, grace)}), flush=True)
        return 0
    if cmd != "serve":
        print("usage: cube_gateway.py [serve|reconcile]", file=sys.stderr)
        return 2
    servers = make_servers(
        gw,
        _env_list("CUBE_GW_API_LISTEN", "127.0.0.1:23000"),
        _env_list("CUBE_GW_PROXY_LISTEN", "127.0.0.1:23080"),
    )
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for t in threads:
        t.start()
    print(
        json.dumps(
            {
                "listening": [
                    f"{s.server_address[0]}:{s.server_address[1]}" for s in servers
                ]
            }
        ),
        flush=True,
    )
    for t in threads:
        t.join()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
