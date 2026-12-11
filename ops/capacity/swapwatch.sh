#!/usr/bin/env bash
# Read-only swap-growth instrumentation (no tuning, no signals, no cgroup writes). Every INTERVAL seconds, logs the swap-out/in delta and, when swap
# grew, the top processes by VmSwap and the per-cgroup reclaim counters (pgscan/pgsteal/swap) of the busiest slices, plus PSI memory and the
# running qemu units. Use: sudo systemd-run --unit swapwatch -p RuntimeMaxSec=86400 -p Nice=19 ops/capacity/swapwatch.sh /srv/data/ci/logs/swapwatch.log
set -u
LOG="${1:-/var/log/swapwatch.log}"; INTERVAL="${INTERVAL:-5}"
vm() { awk -v k="$1" '$1==k{print $2}' /proc/vmstat; }
po=$(vm pswpout); pi=$(vm pswpin)
while sleep "$INTERVAL"; do
  no=$(vm pswpout); ni=$(vm pswpin); d=$(( (no-po)*4/1024 )); di=$(( (ni-pi)*4/1024 )); po=$no; pi=$ni
  if [ "$d" -ge 8 ] || [ "$di" -ge 64 ]; then
    {
      echo "=== $(date -u +%FT%TZ) swapout=${d}MiB swapin=${di}MiB $(grep -E '^(MemAvailable|SwapFree|Cached)' /proc/meminfo | tr -s ' ' | tr '\n' ' ') psi: $(head -1 /proc/pressure/memory)"
      echo "-- top VmSwap"; for p in /proc/[0-9]*; do awk '/^Name/{n=$2}/^VmSwap/{if($2>51200)printf "%d MiB %s pid=%s\n",$2/1024,n,"'"${p#/proc/}"'"}' "$p/status" 2>/dev/null; done | sort -rn | head -5
      echo "-- cgroups reclaiming (pgsteal delta not kept; absolute counters)"
      for c in /sys/fs/cgroup/sbam-ci.slice /sys/fs/cgroup/machine.slice /sys/fs/cgroup/system.slice /sys/fs/cgroup/user.slice; do
        [ -r "$c/memory.stat" ] && echo "$(basename $c) cur=$(( $(cat $c/memory.current)/1048576 ))MiB swap=$(( $(cat $c/memory.swap.current 2>/dev/null || echo 0)/1048576 ))MiB $(grep -E '^(pgscan|pgsteal) ' $c/memory.stat | tr '\n' ' ')"
      done
      echo "-- qemu units: $(systemctl list-units --no-legend 'sbam-ci-vm*' 2>/dev/null | wc -l) CI VMs; $(pgrep -c qemu-system) qemu total"
    } >> "$LOG"
  fi
done
