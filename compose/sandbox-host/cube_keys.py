#!/usr/bin/env python3
"""Manage the CubeSandbox gateway's principals (compose/sandbox-host/cube_gateway.py).

  cube_keys.py add NAME ROLE [--max-live N] [--max-ttl S] [--default-ttl S] [--max-cpu N] [--max-memory-mb N]
  cube_keys.py revoke NAME
  cube_keys.py list

`add` prints the new token ONCE on stdout and stores only its SHA-256 in the keys file, so a token that is
lost is replaced (revoke, add), never recovered. Hand it to its owner over a private channel; it is not
logged and must never be committed. The keys file is rewritten atomically, mode 0600.

Roles: developer (own sandboxes only; no network rules, volumes, fork or snapshot), service (the hosted BAM
worker: may pass network allow-lists), admin (everything, all sandboxes).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
import tempfile

DEFAULT_PATH = "/srv/data/cubesandbox/secrets/keys.json"
ROLES = ("developer", "service", "admin")
DEFAULTS = {
    "developer": {
        "max_live": 2,
        "max_ttl_s": 900,
        "default_ttl_s": 300,
        "max_cpu": 1,
        "max_memory_mb": 1024,
    },
    "service": {
        "max_live": 6,
        "max_ttl_s": 1800,
        "default_ttl_s": 300,
        "max_cpu": 2,
        "max_memory_mb": 2048,
    },
    "admin": {
        "max_live": 6,
        "max_ttl_s": 3600,
        "default_ttl_s": 300,
        "max_cpu": 2,
        "max_memory_mb": 2048,
    },
}


def _load(path: str) -> dict:
    if not os.path.exists(path):
        return {"principals": {}}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _save(path: str, data: dict) -> None:
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".keys-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def add(path: str, name: str, role: str, overrides: dict[str, int]) -> str:
    if role not in ROLES:
        raise SystemExit(f"role must be one of {', '.join(ROLES)}")
    if not name.replace("-", "").replace("_", "").isalnum():
        raise SystemExit("name may contain letters, digits, - and _ only")
    data = _load(path)
    if name in data["principals"]:
        raise SystemExit(f"{name} already exists: revoke it first to rotate its token")
    token = "cbk_" + secrets.token_urlsafe(32)
    entry = {
        "role": role,
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        **DEFAULTS[role],
    }
    entry.update({k: v for k, v in overrides.items() if v is not None})
    data["principals"][name] = entry
    _save(path, data)
    return token


def revoke(path: str, name: str) -> None:
    data = _load(path)
    if name not in data["principals"]:
        raise SystemExit(f"no principal named {name}")
    del data["principals"][name]
    _save(path, data)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--keys", default=os.environ.get("CUBE_GW_KEYS", DEFAULT_PATH))
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("name")
    a.add_argument("role", choices=ROLES)
    for flag in ("max-live", "max-ttl", "default-ttl", "max-cpu", "max-memory-mb"):
        a.add_argument(f"--{flag}", type=int)
    r = sub.add_parser("revoke")
    r.add_argument("name")
    sub.add_parser("list")
    args = ap.parse_args(argv[1:])
    if args.cmd == "add":
        overrides = {
            "max_live": args.max_live,
            "max_ttl_s": args.max_ttl,
            "default_ttl_s": args.default_ttl,
            "max_cpu": args.max_cpu,
            "max_memory_mb": args.max_memory_mb,
        }
        print(add(args.keys, args.name, args.role, overrides))
    elif args.cmd == "revoke":
        revoke(args.keys, args.name)
        print(f"revoked {args.name}", file=sys.stderr)
    else:
        for name, p in sorted(_load(args.keys)["principals"].items()):
            print(
                f"{name}\t{p['role']}\tmax_live={p['max_live']}\tmax_ttl_s={p['max_ttl_s']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
