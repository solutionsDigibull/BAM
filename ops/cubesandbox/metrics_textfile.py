#!/usr/bin/env python3
"""Writes CubeSandbox / backup / vault health as a node_exporter textfile (the existing monitoring stack reads
/srv/data/monitoring/textfile through --collector.textfile.directory), so Prometheus needs no token, no new scrape job and no
network path to the gateway. Run by cubesandbox-metrics.timer every minute. Stdlib only; a value it cannot read is reported as
absent-by-failure (`..._up 0`), never as a healthy zero.

Environment (from /etc/digibull/cubesandbox.env): CUBE_GW, EGRESS_URL, EGRESS_TOKEN_FILE, CUBE_ADMIN_TOKEN_FILE, CUBE_HOST_ROOT,
TEXTFILE_DIR (default /srv/data/monitoring/textfile).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

OUT = Path(os.environ.get("TEXTFILE_DIR", "/srv/data/monitoring/textfile")) / "cubesandbox.prom"
HOST_ROOT = Path(os.environ.get("CUBE_HOST_ROOT", "/srv/data/cubesandbox"))


def get(url: str, token_file: str | None) -> tuple[int, str]:
    req = urllib.request.Request(url)
    if token_file:
        req.add_header("Authorization", "Bearer " + Path(token_file).read_text().strip())
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""
    except OSError:
        return 0, ""


def unit(name: str, prop: str) -> str:
    return subprocess.run(["systemctl", "show", name, "-p", prop, "--value"], capture_output=True, text=True).stdout.strip()


def main() -> None:
    lines: list[str] = []
    gauge = lambda n, v, h: lines.extend([f"# HELP {n} {h}", f"# TYPE {n} gauge", f"{n} {v}"])  # noqa: E731
    gw = os.environ.get("CUBE_GW", "").rstrip("/")
    code, body = get(gw + "/metrics", os.environ.get("CUBE_ADMIN_TOKEN_FILE")) if gw else (0, "")
    gauge("cubesandbox_gateway_up", 1 if code == 200 else 0, "1 when the gateway answered /metrics as admin.")
    if code == 200:  # pass the gateway's own metrics through, unchanged
        lines.extend(l for l in body.splitlines() if l and not l.startswith("cube_gateway_up"))
    ev = os.environ.get("EGRESS_URL", "").rstrip("/")
    code, body = get(ev + "/healthz", os.environ.get("EGRESS_TOKEN_FILE")) if ev else (0, "")
    gauge("cubesandbox_evidence_up", 1 if code == 200 else 0, "1 when capture is up and its output is understood.")
    for u in ("cubesandbox-guest", "cubesandbox-gateway", "cubesandbox-egress"):
        lines.append(f'cubesandbox_unit_active{{unit="{u}"}} {1 if unit(u + ".service", "ActiveState") == "active" else 0}')
    res = unit("cubesandbox-canary.service", "Result")
    ts = unit("cubesandbox-canary.service", "ExecMainExitTimestampMonotonic")
    gauge("cubesandbox_canary_success", 1 if res == "success" else 0, "1 when the last canary run passed.")
    try:
        last = subprocess.run(["systemctl", "show", "cubesandbox-canary.service", "-p", "ExecMainExitTimestamp", "--value"],
                              capture_output=True, text=True).stdout.strip()
        epoch = int(subprocess.run(["date", "-d", last, "+%s"], capture_output=True, text=True).stdout.strip())
        gauge("cubesandbox_canary_last_run_timestamp_seconds", epoch, "Unix time of the last canary run.")
    except (ValueError, OSError):
        pass
    _ = ts
    state = HOST_ROOT / "state" / "template.env"
    gauge("cubesandbox_template_registered", 1 if state.is_file() else 0, "1 when a template state file exists.")
    log = Path("/var/lib/sbam-backup/log.jsonl")
    try:
        last = json.loads(log.read_text().strip().splitlines()[-1])
        fin = time.mktime(time.strptime(last["finished"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
        gauge("sbam_backup_last_ok", 1 if last["result"] == "OK" else 0, "1 when the last BAM backup set was OK.")
        gauge("sbam_backup_last_finished_timestamp_seconds", int(fin), "Unix time the last BAM backup set finished.")
    except (OSError, ValueError, KeyError, IndexError):
        gauge("sbam_backup_last_ok", 0, "1 when the last BAM backup set was OK.")
    c, _b = get("http://127.0.0.1:8200/v1/sys/health", None)
    gauge("sbam_vault_unsealed", 1 if c == 200 else 0, "1 when OpenBao is unsealed and active (HTTP 200).")
    gauge("cubesandbox_metrics_written_timestamp_seconds", int(time.time()), "When this file was written.")
    tmp = OUT.with_suffix(".prom.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, OUT)


if __name__ == "__main__":
    main()
