#!/usr/bin/env python3
"""End-to-end canary for the shared CubeSandbox host: one probing sandbox, then the evidence it must have produced.

It proves the whole path a certifying run depends on: create through the gateway, an allow-listed destination is
forwarded, a refused one is blocked, both appear in the evidence service with the right verdicts, a clean sandbox
yields an empty 200, and everything is destroyed. Exit 0 = healthy; anything else prints why (never a token).
Run by `cubesandbox-canary.timer`. Environment: CUBE_GW (http://host:23000), CUBE_HOST_IP, CUBE_GW_PROXY_PORT,
CUBE_TEMPLATE_ALIAS, CUBE_TOKEN_FILE (a service principal), EGRESS_URL, EGRESS_TOKEN_FILE.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import warnings

import cubesandbox as cs

warnings.filterwarnings("ignore")
ALLOWED = "203.0.113.9"  # TEST-NET-3: never routed, so "forwarded" means the policy let it out, nothing more
BLOCKED = "1.1.1.1"


def evidence(url: str, token: str, vm: str) -> tuple[int, list[dict[str, object]]]:
    req = urllib.request.Request(f"{url}/egress/{vm}", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, [json.loads(x) for x in r.read().decode().splitlines() if x.strip()]
    except urllib.error.HTTPError as e:
        return e.code, []


def main() -> int:
    host = os.environ["CUBE_HOST_IP"]
    token = open(os.environ["CUBE_TOKEN_FILE"], encoding="utf-8").read().strip()
    etoken = open(os.environ["EGRESS_TOKEN_FILE"], encoding="utf-8").read().strip()
    url = os.environ["EGRESS_URL"].rstrip("/")
    alias = os.environ["CUBE_TEMPLATE_ALIAS"]
    cfg = cs.Config(
        api_url=os.environ["CUBE_GW"],
        api_key=token,
        proxy_node_ip=host,
        proxy_port=int(os.environ.get("CUBE_GW_PROXY_PORT", "23080")),
    )
    for stale in cs.Sandbox.list(config=cfg):  # a run that died mid-way (a restart) must not block this one
        cs.Sandbox.connect(str(stale["sandboxID"]), config=cfg).kill()
    problems: list[str] = []
    probe = (
        "import socket\n"
        f"for h,p in (('{BLOCKED}',443),('{ALLOWED}',80)):\n"
        "    s=socket.socket(); s.settimeout(2)\n"
        "    try: s.connect((h,p))\n"
        "    except Exception: pass\n"
    )
    t0 = time.monotonic()
    box = cs.Sandbox.create(alias, timeout=90, network={"allow_out": [f"{ALLOWED}/32"]}, config=cfg)
    try:
        box.files.write("/work/p.py", probe, user="sbam")
        box.commands.run("python /work/p.py", user="sbam", timeout=30)
        status, events = evidence(url, etoken, box.sandbox_id)
    finally:
        box.kill()
    got = {(e["dst_host"], e["dst_port"]): e["verdict"] for e in events}
    if status != 200:
        problems.append(f"evidence answered {status} for a probing sandbox")
    if got.get((BLOCKED, 443)) != "BLOCK":
        problems.append(f"{BLOCKED}:443 should be BLOCK, evidence says {got.get((BLOCKED, 443))}")
    if got.get((ALLOWED, 80)) != "ALLOW":
        problems.append(f"{ALLOWED}:80 should be ALLOW, evidence says {got.get((ALLOWED, 80))}")

    clean = cs.Sandbox.create(alias, timeout=60, config=cfg)
    try:
        clean.commands.run("true", user="sbam", timeout=20)
        time.sleep(1)
        status, events = evidence(url, etoken, clean.sandbox_id)
    finally:
        clean.kill()
    if status != 200 or events:
        problems.append(f"a clean sandbox should give an empty 200, got {status} with {len(events)} events")

    left = len(cs.Sandbox.list(config=cfg))
    if left:
        problems.append(f"{left} sandbox(es) left alive")
    took = time.monotonic() - t0
    if problems:
        print("canary FAILED:", "; ".join(problems), file=sys.stderr)
        return 1
    print(f"canary ok in {took:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
