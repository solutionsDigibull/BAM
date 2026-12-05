#!/usr/bin/env bash
# Read-only HostCap shadow collector (S0). Every INTERVAL seconds appends ONE JSON line: declared vs observed memory per runtime (hostcap.py shadow), host
# memory/swap/PSI and the number of CI VMs. It changes nothing: no lease, no limit, no signal. Bounded by systemd RuntimeMaxSec.
# Use: sudo systemd-run --unit hostcap-shadow -p RuntimeMaxSec=604800 -p Nice=19 -p ProtectSystem=strict -p ReadWritePaths=/srv/data/ci/logs \
#        ops/capacity/shadowwatch.sh <hostcap.py> <capacity.shadow.json> /srv/data/ci/logs/hostcap-shadow.jsonl
set -u
HC="${1:?hostcap.py}"; CFG="${2:?config}"; LOG="${3:?log file}"; INTERVAL="${INTERVAL:-300}"
export HOSTCAP_LEASE_DIR="${HOSTCAP_LEASE_DIR:-/nonexistent/hostcap}"   # shadow is read-only: an absent ledger reads as empty
while :; do
  python3 -I - "$HC" "$CFG" >> "$LOG" 2>&1 <<'PY'
import json, subprocess, sys, time
hc, cfg = sys.argv[1:3]
def meminfo():
    d = {}
    for l in open('/proc/meminfo'):
        k, v = l.split(':'); d[k] = int(v.split()[0]) // 1024
    return d
def psi():
    return float(open('/proc/pressure/memory').readline().split('avg10=')[1].split()[0])
row = {"t": time.strftime('%FT%TZ', time.gmtime())}
try:
    out = subprocess.run([sys.executable, '-I', hc, '--config', cfg, 'shadow'], capture_output=True, text=True, timeout=120)
    row["shadow"] = json.loads(out.stdout)["runtimes"] if out.returncode == 0 else {"error": (out.stdout + out.stderr)[-200:]}
except Exception as exc:  # the collector must never stop on one bad sample
    row["shadow"] = {"error": repr(exc)[:200]}
m = meminfo()
row.update(mem_avail_mib=m["MemAvailable"], swap_used_mib=m["SwapTotal"] - m["SwapFree"], psi_some_avg10=psi())
row["ci_vms"] = len(subprocess.run(['systemctl', 'list-units', '--no-legend', 'sbam-ci-vm*'], capture_output=True, text=True).stdout.splitlines())
print(json.dumps(row, separators=(',', ':')))
PY
  sleep "$INTERVAL"
done
