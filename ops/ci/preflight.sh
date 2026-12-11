#!/usr/bin/env bash
# Hardware and host preflight for the shared CI service (same role as `cubesandbox-host.sh preflight`). Read-only. Exit 1 on any FAIL.
#   ops/ci/preflight.sh [--env /etc/digibull/ci.env]
set -uo pipefail
ENVFILE=/etc/digibull/ci.env; [ "${1:-}" = --env ] && ENVFILE="$2"
set -a; [ -r "$ENVFILE" ] && . "$ENVFILE"; set +a
: "${CI_VM_CPUS:=4}" "${CI_VM_MEM_MB:=8192}" "${CI_DATA_ROOT:=/srv/data/ci}" "${CI_MIN_AVAIL_MEM_MB:=16384}" "${CI_MIN_FREE_DISK_GB:=80}" "${CI_MAX_JOBS:=1}"
fail=0
ok()   { printf 'PASS  %s\n' "$*"; }
bad()  { printf 'FAIL  %s\n' "$*"; fail=1; }
warn() { printf 'WARN  %s\n' "$*"; }
[ -e /dev/kvm ] && [ -r /dev/kvm ] && [ -w /dev/kvm ] && ok "/dev/kvm usable by $(id -un)" || bad "/dev/kvm missing or not usable (user must be in group kvm)"
grep -qE 'vmx|svm' /proc/cpuinfo && ok "CPU virtualization extensions present" || bad "no vmx/svm in /proc/cpuinfo"
t="$(nproc)"; need=$((CI_VM_CPUS * CI_MAX_JOBS)); [ "$t" -ge $((need + 4)) ] && ok "$t threads for $need CI vCPUs (the rest stays for other workloads)" || bad "$t threads is too few for $need CI vCPUs"
avail="$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)"
[ "$avail" -ge "$CI_MIN_AVAIL_MEM_MB" ] && ok "MemAvailable ${avail} MiB >= admission floor ${CI_MIN_AVAIL_MEM_MB} MiB" || warn "MemAvailable ${avail} MiB is below the admission floor ${CI_MIN_AVAIL_MEM_MB} MiB: jobs would be held until memory frees up"
[ "$avail" -ge $((CI_VM_MEM_MB * CI_MAX_JOBS)) ] && ok "enough memory right now for $CI_MAX_JOBS job VM(s) of ${CI_VM_MEM_MB} MiB" || bad "not enough available memory for $CI_MAX_JOBS job VM(s) of ${CI_VM_MEM_MB} MiB"
mkdir -p "$CI_DATA_ROOT" 2>/dev/null; free_gb="$(df -BG --output=avail "$(dirname "$CI_DATA_ROOT")" 2>/dev/null | tail -1 | tr -dc 0-9)"
[ "${free_gb:-0}" -ge "$CI_MIN_FREE_DISK_GB" ] && ok "${free_gb} GiB free for $CI_DATA_ROOT" || bad "only ${free_gb:-?} GiB free for $CI_DATA_ROOT (need $CI_MIN_FREE_DISK_GB)"
for t in qemu-system-x86_64 qemu-img cloud-localds genisoimage systemd-run curl jq python3; do command -v "$t" >/dev/null && ok "tool $t" || bad "missing tool $t"; done
[ -x /usr/sbin/nft ] || command -v nft >/dev/null && ok "nft present (job VM egress filter)" || bad "nft missing: job VMs would have unfiltered egress, refusing"
[ -f /sys/fs/cgroup/cgroup.controllers ] && ok "cgroup v2" || bad "cgroup v2 required (slice limits)"
[ "$(systemctl --version | awk 'NR==1{print $2}')" -ge 250 ] 2>/dev/null && ok "systemd >= 250" || bad "systemd too old"
if [ -r "${CI_GUEST_IMAGE:-/nonexistent}" ]; then ok "guest base image present"; else warn "guest base image ${CI_GUEST_IMAGE:-unset} not present: golden.sh build will download Debian 13 genericcloud"; fi
for u in "${CI_CONTROLLER_USER:-sbam-ci-ctl}" "${CI_VM_USER:-sbam-ci-vm}"; do id "$u" >/dev/null 2>&1 && ok "user $u exists" || warn "user $u does not exist yet (install.sh creates it)"; done
echo "context: load $(cut -d' ' -f1-3 /proc/loadavg), $(pgrep -c qemu-system || true) qemu process(es) already running, $(docker ps -q 2>/dev/null | wc -l) containers"
[ "$fail" = 0 ] && echo "preflight: OK" || echo "preflight: FAILED"; exit "$fail"
