#!/usr/bin/env python3
"""Release manifest and compatibility check for the shared CubeSandbox host (ADR 0054).

  manifest.py RELEASE_DIR [--host-root DIR] [--write]   print (or write RELEASE_DIR/release.json) and exit 1 on a break

A release only works if three things agree, and nothing else enforces it at deploy time:

  worker_template_build_hash  the constant the BAM workers of this commit compare every VM's /etc/sbam-template with
  template_build_hash         what this commit's harness, Dockerfile and base image hash to (scripts/sandbox_template_hash.py)
  registered_template_hash    the build hash of the template the host has registered (state/template.env)

The first two must be equal (a unit test says so in CI; this repeats it at the moment of deployment). The third being
different is not an error: it means the host still serves the previous template and `ensure` will build this commit's.
The manifest also records the contract versions of the gateway and the evidence service, so a relocation or an upgrade can be
checked against what the clients and the workers expect. Stdlib only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

GATEWAY_API = "cube-gateway/1"  # request policy and routes: bump when a client-visible rule changes
EVIDENCE_API = "egress-evidence/1"  # GET /egress/<vm_id>: JSONL EgressEvent, 200/404/409/503 semantics
MIN_CUBESANDBOX = "0.8.0"  # cubecli/cubemastercli version the guest was proven with
PROGRAMS = ("cube_gateway.py", "cube_keys.py", "egress_service.py", "canary.py", "dev_smoke.py",
            "loadtest.py", "security_check.py")
CONSTANT = "server/workers/sbam_workers/sandbox/template_build.py"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_state(host_root: Path | None) -> dict[str, str]:
    out: dict[str, str] = {}
    f = host_root / "state" / "template.env" if host_root else None
    if f and f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            out[k] = v
    return out


def build(release: Path, host_root: Path | None) -> tuple[dict[str, object], list[str]]:
    problems: list[str] = []
    computed = subprocess.run(
        [sys.executable, "-I", str(release / "scripts" / "sandbox_template_hash.py"), "hash"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    m = re.search(r'TEMPLATE_BUILD_HASH: Final = \(\s*"(sha256:[0-9a-f]{64})"', (release / CONSTANT).read_text("utf-8"))
    worker = m.group(1) if m else ""
    if worker != computed:
        problems.append(f"the workers of this commit expect template build hash {worker[:19]}..., "
                        f"its harness hashes to {computed[:19]}...: run scripts/sandbox_template_hash.py update and commit")
    state = read_state(host_root)
    registered = state.get("BUILD_HASH", "")
    commit_file = release / "SOURCE_COMMIT"
    manifest: dict[str, object] = {
        "schema": 1,
        "bam_commit": commit_file.read_text().strip() if commit_file.is_file() else "unknown",
        "worker_template_build_hash": worker,
        "template_build_hash": computed,
        "registered_template_hash": registered or None,
        "registered_template_alias": state.get("ALIAS") or None,
        "template_status": ("n/a" if not registered else "current" if registered == computed
                            else "host still serves the previous template; ensure will build this one"),
        "gateway_api": GATEWAY_API,
        "evidence_api": EVIDENCE_API,
        "min_cubesandbox": MIN_CUBESANDBOX,
        "programs": {p: sha(release / "compose" / "sandbox-host" / p) for p in PROGRAMS
                     if (release / "compose" / "sandbox-host" / p).is_file()},
    }
    return manifest, problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("release")
    ap.add_argument("--host-root")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    release = Path(a.release)
    manifest, problems = build(release, Path(a.host_root) if a.host_root else None)
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    if a.write:
        (release / "release.json").write_text(text, encoding="utf-8")
    print(text, end="")
    for p in problems:
        print(f"INCOMPATIBLE: {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
