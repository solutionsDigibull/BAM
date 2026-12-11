# Common prologue of every profiling workload (runs INSIDE a job VM as the unprivileged job user). Output protocol: lines starting with "@@" are
# written live to the serial console through `sudo tee` (a non-root write to /dev/ttyS0 fails in this guest), so a job that wedges or is
# OOM-killed still reports what it measured. The driver (ops/ci/profile_bench.py) parses them.
set -u
export HOME=/home/runner
export PATH="$HOME/.local/bin:$HOME/node/bin:$HOME/.cargo/bin:$PATH"
export CI=true LLM_PROVIDER=mock
cd "$HOME"; OUT="$HOME/out"; mkdir -p "$OUT"
now() { date +%s.%N; }
emit() { echo "@@$*" | sudo tee -a /dev/ttyS0 >/dev/null; }
secs() { awk -v a="$1" -v b="$2" 'BEGIN{printf "%.1f", b-a}'; }
emit "BEGIN $(now) mem_total_kb=$(awk '/MemTotal/{print $2}' /proc/meminfo) cpus=$(nproc)"
# guest sampler: available memory, anonymous memory, PSI totals (memory some/full, io some, cpu some), every 5 s
( while :; do
    emit "S $(now) $(awk '/MemAvailable/{print $2}' /proc/meminfo) $(awk '/AnonPages/{print $2}' /proc/meminfo) $(awk '/^some/{split($5,a,"=");print a[2]}' /proc/pressure/memory) $(awk '/^full/{split($5,a,"=");print a[2]}' /proc/pressure/memory) $(awk '/^some/{split($5,a,"=");print a[2]}' /proc/pressure/io) $(awk '/^some/{split($5,a,"=");print a[2]}' /proc/pressure/cpu) $(awk '/^SwapTotal/{t=$2}/^SwapFree/{f=$2}END{print t-f}' /proc/meminfo)"
    sleep 5; done ) &
SAMPLER=$!
phase() { # phase NAME CMD...: run, log to out/NAME.log, report rc and seconds; on failure show the log tail
  local n="$1"; shift; local s e rc; s=$(now)
  "$@" > "$OUT/$n.log" 2>&1; rc=$?; e=$(now)
  emit "PHASE $n rc=$rc secs=$(secs "$s" "$e")"
  [ "$rc" -eq 0 ] || { emit "TAIL $n"; tail -12 "$OUT/$n.log" | while IFS= read -r l; do emit "T $l"; done; }
  return "$rc"
}
finish() {
  kill "$SAMPLER" 2>/dev/null
  emit "DISK_USED_MB $(df -m --output=used / | tail -1 | tr -dc 0-9)"
  emit "GUEST_OOM_KILLS $(sudo dmesg 2>/dev/null | grep -ci 'out of memory')"
  emit "END $(now)"
}
trap finish EXIT
setup_tools() { # uv, Node (client/.nvmrc major), pnpm: what the setup-* actions do on a hosted runner
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  if ! command -v node >/dev/null; then
    major=22; f=$(curl -fsSL "https://nodejs.org/dist/latest-v$major.x/SHASUMS256.txt" | awk '/linux-x64.tar.xz/{print $2}')
    mkdir -p "$HOME/node" && curl -fsSL "https://nodejs.org/dist/latest-v$major.x/$f" | tar -xJ -C "$HOME/node" --strip-components=1
  fi
  command -v pnpm >/dev/null || npm install -g --prefix "$HOME/node" pnpm@10.33.2
  uv --version; node --version; pnpm --version
}
clone() { # clone [full]
  if [ "${1:-}" = full ]; then git clone -q https://github.com/solutionsDigibull/BAM.git repo; else git clone -q --depth 1 --branch dev https://github.com/solutionsDigibull/BAM.git repo; fi
}
# shard_pytest N SERVERDIR "pytest args before files" FILE...: split FILE... into N groups balanced by size, run N pytest processes at once, fail if any fails.
# Same tests, same assertions, only run side by side (no new dependency: the lock files stay untouched).
shard_pytest() {
  local n="$1" dir="$2" pre="$3"; shift 3
  local i pids=() rc=0
  python3 - "$n" "$@" > "$OUT/shards.txt" <<'PY'
import os, sys
n = int(sys.argv[1]); files = sys.argv[2:]
groups = [[] for _ in range(n)]; load = [0] * n
for f in sorted(files, key=lambda p: -os.path.getsize(p)):
    i = load.index(min(load)); groups[i].append(f); load[i] += os.path.getsize(f)
for g in groups: print(" ".join(g))
PY
  i=0
  while IFS= read -r grp; do
    [ -n "$grp" ] || continue
    ( cd "$dir" && uv run --no-sync pytest $pre $grp -q -p no:cacheprovider > "$OUT/shard$i.log" 2>&1 ) & pids+=($!); i=$((i+1))
  done < "$OUT/shards.txt"
  for p in "${pids[@]}"; do wait "$p" || rc=1; done
  for j in $(seq 0 $((i-1))); do tail -1 "$OUT/shard$j.log"; done > "$OUT/shard-summary.txt"
  return $rc
}
# shard_ids N SERVERDIR PYTEST-PATH...: collect every test id, deal them round-robin into N groups (a single file may hold most of the suite, so files cannot be
# the unit), run N pytest processes at once from the same checkout. Same tests, same assertions. Pass count of the shards must equal the collected count.
shard_ids() {
  local n="$1" dir="$2"; shift 2
  local i pids=() rc=0
  ( cd "$dir" && uv run --no-sync pytest "$@" --collect-only -q -p no:cacheprovider 2>/dev/null | grep '::' ) > "$OUT/ids.txt"
  emit "IDS $(wc -l < "$OUT/ids.txt")"
  for i in $(seq 0 $((n-1))); do awk -v n="$n" -v i="$i" 'NR%n==i' "$OUT/ids.txt" > "$OUT/ids.$i"; done
  for i in $(seq 0 $((n-1))); do
    ( cd "$dir" && xargs -s 1900000 -d '\n' -a "$OUT/ids.$i" uv run --no-sync pytest -q -p no:cacheprovider > "$OUT/shard$i.log" 2>&1 ) & pids+=($!)
  done
  for p in "${pids[@]}"; do wait "$p" || rc=1; done
  for i in $(seq 0 $((n-1))); do tail -1 "$OUT/shard$i.log"; done > "$OUT/shard-summary.txt"
  emit "SHARD_TOTALS passed=$(cat "$OUT"/shard*.log | grep -aoE '[0-9]+ passed' | awk '{s+=$1} END{print s+0}') failed=$(cat "$OUT"/shard*.log | grep -aoE '[0-9]+ failed' | awk '{s+=$1} END{print s+0}') errors=$(cat "$OUT"/shard*.log | grep -aoE '[0-9]+ error' | awk '{s+=$1} END{print s+0}') skipped=$(cat "$OUT"/shard*.log | grep -aoE '[0-9]+ skipped' | awk '{s+=$1} END{print s+0}')"
  return $rc
}
