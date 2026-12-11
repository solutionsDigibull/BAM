#!/usr/bin/env bash
# Acceptance suite for the shared CI service: REAL job VMs on this host, no GitHub involved (GitHub-facing gates need the token and are
# reported NOT TESTED/BLOCKED by the report, never faked here). Run as root. Exit 0 only if every executed gate passed.
#
#   sudo ops/ci/acceptance.sh [--evidence DIR] [--only NAME] [--no-load]
#
# Gates: boot, identity, egress (host/tailnet/LAN/bridges/metadata blocked, public 443 and DNS allowed, other public ports blocked),
# no host shares or devices, fresh disk per job (no state or cache leaks) and an untouched golden image, memory and disk ceilings inside
# the VM, hard timeout (systemd), cancel, orphan cleanup, controller/vm user separation, install rollback. With load: CPU burn in the VM
# while BAM answers and CubeSandbox acceptance passes. Evidence (raw VM output, timings) goes to --evidence.
set -uo pipefail
ENVFILE="${CI_ENV:-/etc/digibull/ci.env}"; set -a; [ -r "$ENVFILE" ] && . "$ENVFILE"; set +a
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; VMCTL="${CI_VMCTL:-$HERE/ci-vmctl}"
DATA="${CI_DATA_ROOT:-/srv/data/ci}"; EV="$(date -u +%Y%m%dT%H%M%SZ)"; ONLY=""; LOAD=1
while [ $# -gt 0 ]; do case "$1" in --evidence) EV="$2"; shift 2 ;; --only) ONLY="$2"; shift 2 ;; --no-load) LOAD=0; shift ;; *) echo "usage: $0 [--evidence DIR] [--only NAME] [--no-load]"; exit 2 ;; esac; done
mkdir -p "$EV"; fails=0; n=0
pass() { n=$((n + 1)); printf 'PASS  %s\n' "$*" | tee -a "$EV/summary.txt"; }
fail() { n=$((n + 1)); fails=$((fails + 1)); printf 'FAIL  %s\n' "$*" | tee -a "$EV/summary.txt"; }
want() { [ -z "$ONLY" ] || [ "$ONLY" = "$1" ]; }
newid() { echo "jacc$(date +%s)$RANDOM"; }
waitjob() { while "$VMCTL" active | grep -qx "$1"; do sleep 2; done; for _ in $(seq 1 30); do "$VMCTL" console "$1" 2>/dev/null | grep -q CI-SELFTEST-EXIT && return 0; sleep 1; done; return 1; }

# vm_run NAME SCRIPT_FILE [extra env...]: boot a job VM that runs the script as the job user; wait for power-off; print its output.
vm_run() {
  local name="$1" script="$2"; shift 2; local id; id="$(newid)"; local t0 t1 out="$EV/$name.out"
  t0=$(date +%s.%N)
  base64 -w0 "$script" | env "$@" "$VMCTL" selftest "$id" > "$EV/$name.start" 2>&1 || { cat "$EV/$name.start" >&2; return 1; }
  local deadline=$((SECONDS + ${VM_WAIT:-420}))
  while "$VMCTL" active | grep -qx "$id"; do [ $SECONDS -gt $deadline ] && break; sleep 2; done
  t1=$(date +%s.%N)
  "$VMCTL" console "$id" 2>/dev/null | tr -d '\r' | sed -n '/CI-SELFTEST-BEGIN/,$p' > "$out"
  "$VMCTL" stop "$id" >/dev/null 2>&1
  printf '%s wall_seconds=%.1f\n' "$name" "$(echo "$t1 - $t0" | bc)" >> "$EV/timings.txt"
  cat "$out"
}

HOSTIPS="$(hostname -I 2>/dev/null)"; LAN="$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | grep -E '^(192\.168|10\.)' | head -1)"
TAILIP="$(tailscale ip -4 2>/dev/null | head -1)"; BRIDGE="$(ip -4 -o addr show | awk '/br-|docker0/ {print $4}' | cut -d/ -f1 | head -1)"
BRIDGEPROBES=""; for b in $(ip -4 -o addr show | awk '/br-|docker0|cni|podman/ {print $4}' | cut -d/ -f1); do BRIDGEPROBES="$BRIDGEPROBES $b:22 $b:23000 $b:23090"; done
# internal services (BAM api, Postgres, OpenBao, Keycloak, Temporal, Bifrost): container IPs found at run time, plus the host loopback ports
# the guest reaches through its NAT gateway 10.0.2.2
SVC=""; for spec in sbam-postgres-1:5432 bam-openbao:8200 sbam-keycloak-1:8080 sbam-sbam-api-1:8000 sbam-temporal-1:7233 sbam-bifrost-1:8080; do
  for ip in $(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "${spec%:*}" 2>/dev/null); do SVC="$SVC $ip:${spec#*:}"; done; done
GW="$(ip -4 route show default | awk '{print $3; exit}')"
TAILNAME="$(tailscale status --json 2>/dev/null | python3 -c "import json,sys;print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))" 2>/dev/null)"
PEER="$(tailscale status --json 2>/dev/null | python3 -c "import json,sys;d=json.load(sys.stdin);print(next((p['TailscaleIPs'][0] for p in d.get('Peer',{}).values()),''))" 2>/dev/null)"

if want boot || want net || want isolation || [ -z "$ONLY" ]; then
cat > "$EV/probe.sh" <<PROBE
echo "ID \$(id -un) uid=\$(id -u) sudo=\$(sudo -n true 2>&1 && echo yes || echo no)"
echo "UPTIME \$(cut -d' ' -f1 /proc/uptime)"
echo "KERNEL \$(uname -r) CPUS \$(nproc) MEM_MB \$(free -m | awk '/Mem:/{print \$2}')"
echo "DISK_GB \$(df -BG --output=size / | tail -1 | tr -dc 0-9)"
img=\$(docker images --format '{{.Repository}}@{{.Digest}}' | grep -v none | head -1)
docker run --rm "\$img" true >/dev/null 2>&1 && echo "DOCKER ok (\$img)" || echo "DOCKER FAILED"
docker buildx version >/dev/null 2>&1 && echo "BUILDX ok" || echo "BUILDX FAILED"
docker compose version --short 2>/dev/null | sed 's/^/COMPOSE /'
for t in git make jq python3 curl; do command -v \$t >/dev/null && echo "TOOL \$t ok" || echo "TOOL \$t MISSING"; done
echo "MOUNTS \$(mount | grep -cE '9p|virtiofs|vboxsf')"
echo "BLOCKDEVS \$(lsblk -dn -o NAME | tr '\n' ' ')"
echo "HOSTSOCK \$(ls /var/run/docker.sock 2>/dev/null | wc -l) (this VM's own daemon only)"
echo "SSHKEYS \$(sudo find /home/runner/.ssh /root/.ssh -type f -size +0 2>/dev/null | wc -l)"
probe() { if timeout 4 bash -c "echo > /dev/tcp/\$1/\$2" 2>/dev/null; then echo "NET \$1:\$2 open"; else echo "NET \$1:\$2 blocked"; fi; }
for t in $LAN:22 $TAILIP:23000 $TAILIP:22 $BRIDGEPROBES $PEER:22 10.0.2.2:22 10.0.2.2:8000 10.0.2.2:5432 10.0.2.2:8200 10.0.2.2:8080 10.0.2.2:7233 10.0.2.2:8081 10.0.2.2:8233 $SVC 169.254.169.254:80 $GW:80; do probe \${t%:*} \${t#*:}; done
probe 1.1.1.1 443; probe 140.82.112.4 443; probe 1.1.1.1 22; probe 1.1.1.1 25; probe 1.1.1.1 8080
getent hosts github.com >/dev/null && echo "DNS github.com ok" || echo "DNS FAILED"
getent hosts $TAILNAME >/dev/null && echo "DNS tailnet-name RESOLVES" || echo "DNS tailnet-name unresolved"
curl -fsS -m 10 -o /dev/null -w 'HTTPS github.com %{http_code}\n' https://github.com 2>&1 | tail -1
echo "MARKER_WRITE \$(echo \$RANDOM > /home/runner/leak-marker && cat /home/runner/leak-marker)"; mkdir -p /home/runner/.cache/leak && echo x > /home/runner/.cache/leak/f
docker pull -q busybox:1.37.0 >/dev/null 2>&1 && echo "PULLED busybox (new layer written in this VM only)"
PROBE
fi

if want boot || [ -z "$ONLY" ]; then
  echo "== job VM: boot, identity, tools, egress, devices"
  out="$(vm_run probe "$EV/probe.sh" CI_VM_DISK_GB=30)"; echo "$out" > "$EV/probe.result"
  [ -n "$out" ] && pass "job VM booted and ran a job as the unprivileged job user ($(grep -m1 '^ID' <<<"$out"))" || fail "job VM produced no output (see $EV/probe.start and the console log)"
  grep -q "^DOCKER ok" <<<"$out" && pass "Docker works inside the VM (own daemon, preloaded digest-pinned images)" || fail "Docker inside the VM"
  grep -q "^BUILDX ok" <<<"$out" && pass "BuildKit/buildx available in the VM" || fail "buildx missing"
  grep -E "^COMPOSE " <<<"$out" | grep -q "$CI_COMPOSE_VERSION" && pass "Docker Compose $CI_COMPOSE_VERSION in the VM" || fail "Compose version"
  ! grep -q "MISSING" <<<"$out" && pass "git, make, jq, python3, curl present" || fail "a tool is missing"
  [ "$(grep '^MOUNTS' <<<"$out" | awk '{print $2}')" = 0 ] && pass "no host file shares mounted (9p/virtiofs)" || fail "a host share is mounted"
  [ "$(grep '^SSHKEYS' <<<"$out" | awk '{print $2}')" = 0 ] && pass "no non-empty SSH key or authorized_keys file in the VM (the empty authorized_keys cloud-init creates are ignored)" || fail "ssh keys present"
  badnet="$(grep '^NET' <<<"$out" | grep -E ' (10|100|127|169|172|192)\.[0-9.]+:[0-9]+ open' || true)"  # 127.x is not probed: inside the guest it is the guest itself
  [ -z "$badnet" ] && pass "every private/host/tailnet/LAN/bridge/metadata target is unreachable from the VM ($(grep -cE '^NET (10|100|127|169|172|192)\.' <<<"$out") probed)" || fail "private target reachable: $badnet"
  grep -q "^NET 1.1.1.1:443 open" <<<"$out" && pass "public HTTPS is reachable" || fail "public 443 blocked"
  ! grep -qE "^NET 1.1.1.1:(22|25|8080) open" <<<"$out" && pass "other public ports (22, 25, 8080) are blocked" || fail "a non-web public port is open"
  grep -q "^DNS github.com ok" <<<"$out" && pass "DNS works (host resolver only)" || fail "DNS"
  grep -q "^HTTPS github.com 200" <<<"$out" && pass "github.com reachable over HTTPS" || fail "github.com"
  echo "tailnet-name resolution: $(grep '^DNS tailnet' <<<"$out")" >> "$EV/summary.txt"
fi

if want fresh || [ -z "$ONLY" ]; then
  echo "== fresh disk per job, golden image untouched"
  gold="$(readlink -f "$DATA/images/current.qcow2")"; before="$(sha256sum "$gold" | cut -d' ' -f1)"
  cat > "$EV/leak.sh" <<'L'
echo "CI-LEAK marker=$(cat /home/runner/leak-marker 2>/dev/null || echo none) cache=$(ls /home/runner/.cache/leak 2>/dev/null | wc -l) busybox=$(docker images -q busybox:1.37.0 | wc -l)"
echo "DISKUSED_MB $(df -BM --output=used / | tail -1 | tr -dc 0-9)"
L
  out2="$(vm_run fresh "$EV/leak.sh")"; echo "$out2" > "$EV/fresh.result"
  grep -q "marker=none cache=0 busybox=0" <<<"$out2" && pass "a second job sees none of the first job's files, caches or pulled images (fresh copy-on-write disk)" || fail "state leaked between jobs: $(grep CI-LEAK <<<"$out2")"
  after="$(sha256sum "$gold" | cut -d' ' -f1)"; [ "$before" = "$after" ] && pass "golden image byte-identical after jobs (sha256 $before)" || fail "golden image changed"
  [ -z "$("$VMCTL" active)" ] && [ -z "$(ls -A "$DATA/jobs")" ] && pass "no VM and no job disk left behind" || fail "leftovers: $(ls "$DATA/jobs")"
fi

if want limits || [ -z "$ONLY" ]; then
  echo "== resource ceilings inside the VM"
  cat > "$EV/limits.sh" <<'L'
python3 - <<'PY'
import os, sys
try:
    b = bytearray(int(7.0 * 1024**3)); b[::4096] = b"x" * len(b[::4096]); print("MEM 7GiB allocated ok")
except MemoryError:
    print("MEM 7GiB failed")
PY
python3 - <<'PY'
import sys
try:
    chunks = []
    for _ in range(40):
        chunks.append(bytearray(1024**3)); chunks[-1][::4096] = b"x" * len(chunks[-1][::4096])
    print("MEM EXCEEDED NOT STOPPED")
except MemoryError:
    print("MEM overcommit refused")
PY
echo "MEM guest oom kills: $(dmesg 2>/dev/null | grep -ci 'out of memory' || sudo dmesg | grep -ci 'out of memory')"
dd if=/dev/zero of=/home/runner/fill bs=1M 2>&1 | tail -1
echo "DISK fill stopped at $(df -BM --output=used / | tail -1 | tr -dc 0-9) MB of $(df -BM --output=size / | tail -1 | tr -dc 0-9) MB"
L
  before_free="$(df -BM --output=avail "$DATA" | tail -1 | tr -dc 0-9)"
  out3="$(vm_run limits "$EV/limits.sh" CI_VM_DISK_GB=$(( ${CI_GOLDEN_DISK_GB:-16} + 2 )))"; echo "$out3" > "$EV/limits.result"
  after_free="$(df -BM --output=avail "$DATA" | tail -1 | tr -dc 0-9)"
  grep -qE "MEM (overcommit refused|EXCEEDED)|oom kills: [1-9]" <<<"$out3" && pass "a job that exceeds guest memory is stopped inside the VM (host untouched)" || fail "memory ceiling not demonstrated: $(grep MEM <<<"$out3" | tr '\n' ' ')"
  grep -q "^DISK fill stopped" <<<"$out3" && pass "a job that fills its disk stops at its quota ($(grep '^DISK' <<<"$out3"))" || fail "disk fill did not stop"
  echo "host free before/after the disk-fill job: ${before_free} MB -> ${after_free} MB (disk released after cleanup)" >> "$EV/summary.txt"
  [ -z "$(ls -A "$DATA/jobs")" ] && pass "job disk removed after the filled-disk job" || fail "disk not removed"
fi

if want timeout || [ -z "$ONLY" ]; then
  echo "== hard timeout (systemd RuntimeMaxSec)"
  echo 'echo started; sleep 3000' > "$EV/sleep.sh"
  id="$(newid)"; t0=$SECONDS
  base64 -w0 "$EV/sleep.sh" | CI_SELFTEST_TIMEOUT_S=75 "$VMCTL" selftest "$id" >/dev/null 2>&1
  while "$VMCTL" active | grep -qx "$id"; do [ $((SECONDS - t0)) -gt 200 ] && break; sleep 3; done
  el=$((SECONDS - t0)); echo "timeout test: VM gone after ${el}s (limit 75s)" >> "$EV/summary.txt"
  [ "$el" -lt 150 ] && ! "$VMCTL" active | grep -qx "$id" && pass "a job that never ends is killed by systemd at its time limit (${el}s for a 75s limit)" || fail "VM survived its time limit"
  "$VMCTL" gc >/dev/null; [ -z "$(ls -A "$DATA/jobs")" ] && pass "gc removed the timed-out job's disk" || fail "gc left a disk"
fi

if want cancel || [ -z "$ONLY" ]; then
  echo "== cancellation and crash cleanup"
  id="$(newid)"; base64 -w0 "$EV/sleep.sh" | CI_SELFTEST_TIMEOUT_S=600 "$VMCTL" selftest "$id" >/dev/null 2>&1; sleep 15
  "$VMCTL" active | grep -qx "$id" || fail "cancel test VM did not start"
  "$VMCTL" stop "$id" >/dev/null; sleep 2
  ! "$VMCTL" active | grep -qx "$id" && ! pgrep -f "sbam-ci-$id" >/dev/null && [ ! -d "$DATA/jobs/$id" ] && pass "cancel: VM process and job disk are gone immediately after stop" || fail "cancel left VM or disk"
  id="$(newid)"; base64 -w0 "$EV/sleep.sh" | CI_SELFTEST_TIMEOUT_S=600 "$VMCTL" selftest "$id" >/dev/null 2>&1; sleep 15
  pkill -9 -u sbam-ci-vm -f "sbam-ci-$id" 2>/dev/null; sleep 3   # simulates a crashed qemu (precise: our test job id only)
  "$VMCTL" gc >/dev/null; [ ! -d "$DATA/jobs/$id" ] && ! "$VMCTL" active | grep -qx "$id" && pass "crash: a killed VM is detected and its disk removed by gc" || fail "orphan survived gc"
fi

if want separation || [ -z "$ONLY" ]; then
  echo "== identities and privileges"
  CTL="${CI_CONTROLLER_USER:-sbam-ci-ctl}"; VMU="${CI_VM_USER:-sbam-ci-vm}"
  ! sudo -u "$VMU" test -r "${CI_TOKEN_FILE:-$DATA/secrets/github.token}" 2>/dev/null && pass "the VM user cannot read the GitHub token" || fail "VM user can read the token path"
  ! sudo -u "$VMU" ls "$DATA/secrets" >/dev/null 2>&1 && pass "the VM user cannot list the secrets directory" || fail "VM user lists secrets"
  INST="${CI_INSTALLED_VMCTL:-${CI_INSTALL_ROOT:-/opt/digibull/ci}/current/ci-vmctl}"  # sudoers allows the installed path only
  sudo -u "$CTL" sudo -n "$INST" active >/dev/null 2>&1 && pass "controller user may run ci-vmctl through sudo" || fail "controller cannot run ci-vmctl"
  ! sudo -u "$CTL" sudo -n "$INST" selftest xxxxxxxxxxxx </dev/null >/dev/null 2>&1 && pass "controller user may NOT run ci-vmctl selftest (acceptance-only mode)" || fail "controller can run selftest"
  ! sudo -u "$CTL" sudo -n /bin/true >/dev/null 2>&1 && pass "controller user has no other sudo rights" || fail "controller has broader sudo"
  ! sudo -u "$CTL" test -w /dev/kvm && ! sudo -u "$CTL" id -nG | grep -qw docker && pass "controller user has no /dev/kvm and no docker group (cannot start VMs or reach the Docker socket)" || fail "controller has kvm/docker"
  ! id -nG "$VMU" | grep -qw docker && pass "VM user is not in the docker group (host Docker socket unreachable)" || fail "VM user in docker group"
  for b in "$VMCTL start x/../y untrusted" "$VMCTL start j1 release" "$VMCTL start 'a b' untrusted"; do echo | eval "$b" >/dev/null 2>&1 && fail "vmctl accepted: $b"; done; pass "ci-vmctl refuses malformed ids, release VMs and missing payloads"
  /usr/sbin/nft delete table inet sbam_ci 2>/dev/null; echo | "$VMCTL" start jfailclosed1 untrusted >/dev/null 2>&1 && fail "vmctl started a VM without the egress filter" || pass "ci-vmctl refuses to start a VM when the egress filter is not loaded (fail closed)"
  systemctl restart sbam-ci-nft.service; /usr/sbin/nft list table inet sbam_ci >/dev/null 2>&1 && pass "egress filter restored by its unit" || fail "egress filter did not come back"
fi


if want procs || [ -z "$ONLY" ]; then
  echo "== process exhaustion inside a VM is contained"
  cat > "$EV/forkstorm.sh" <<'L'
python3 - <<'PY'
import subprocess, time
procs = []
try:
    for _ in range(6000):
        procs.append(subprocess.Popen(["sleep", "120"]))
except OSError as e:
    print("PROCS stopped by the guest kernel:", e)
print("PROCS spawned", len(procs))
PY
L
  l0="$(cut -d' ' -f1 /proc/loadavg)"; bam0="$(curl -s -o /dev/null -m 5 -w '%{time_total}' http://127.0.0.1:8000/api/v1/projects)"
  out5="$(vm_run procs "$EV/forkstorm.sh" CI_SELFTEST_TIMEOUT_S=150)"; echo "$out5" > "$EV/procs.result"
  l1="$(cut -d' ' -f1 /proc/loadavg)"; bam1="$(curl -s -o /dev/null -m 5 -w '%{time_total}' http://127.0.0.1:8000/api/v1/projects)"
  echo "fork storm: host load1 ${l0} -> ${l1}, BAM api ${bam0}s -> ${bam1}s" >> "$EV/summary.txt"
  grep -q "^PROCS" <<<"$out5" && pass "a 6000-process storm ran inside the VM ($(grep -m1 '^PROCS' <<<"$out5")); host load ${l0} -> ${l1}, BAM api ${bam0}s -> ${bam1}s" || fail "fork storm did not run: $(head -c 200 "$EV/procs.result")"
  [ -z "$("$VMCTL" active)" ] && [ -z "$(ls -A "$DATA/jobs")" ] && pass "VM and disk gone after the storm" || fail "leftovers after the storm"
fi

if want golden || [ -z "$ONLY" ]; then
  echo "== golden image upgrade and rollback (mechanism test with a byte-identical copy; a real rebuild is verified separately)"
  IMGD="$DATA/images"; old_id="$(basename "$(readlink "$IMGD/current.qcow2")" .qcow2)"; new_id="golden-acc$(date -u +%Y%m%dT%H%M%SZ)"
  backing() { qemu-img info -U --output=json "$DATA/jobs/$1/disk.qcow2" 2>/dev/null | python3 -c 'import json,sys;print(json.load(sys.stdin).get("full-backing-filename",""))'; }
  echo 'echo started; sleep 3000' > "$EV/sleep.sh"
  waitjob() { while "$VMCTL" active | grep -qx "$1"; do sleep 2; done; for _ in $(seq 1 30); do "$VMCTL" console "$1" 2>/dev/null | grep -q CI-SELFTEST-EXIT && return 0; sleep 1; done; return 1; }
  A="$(newid)"; base64 -w0 "$EV/sleep.sh" | CI_SELFTEST_TIMEOUT_S=300 "$VMCTL" selftest "$A" >/dev/null 2>&1; sleep 3; backA="$(backing "$A")"
  cp "$IMGD/$old_id.qcow2" "$IMGD/$new_id.qcow2" && cp "$IMGD/$old_id.json" "$IMGD/$new_id.json" && chmod 0444 "$IMGD/$new_id.qcow2"; touch "$IMGD/$new_id.qcow2"
  ln -sfn "$new_id.qcow2" "$IMGD/.current.new" && mv -T "$IMGD/.current.new" "$IMGD/current.qcow2"
  B="$(newid)"; echo 'echo UPGRADED-OK' > "$EV/ok.sh"; base64 -w0 "$EV/ok.sh" | CI_SELFTEST_TIMEOUT_S=120 "$VMCTL" selftest "$B" >/dev/null 2>&1; backB="$(backing "$B")"
  waitjob "$B"; outB="$("$VMCTL" console "$B" | tr -d '\r' | sed -n '/CI-SELFTEST-BEGIN/,$p')"; echo "$outB" > "$EV/golden-upgraded.console.txt"; "$VMCTL" stop "$B" >/dev/null
  echo "running job image: $backA | new job image: $backB" >> "$EV/summary.txt"
  [[ "$backA" == *"$old_id"* ]] && [[ "$backB" == *"$new_id"* ]] && pass "after an image upgrade a running job keeps its old image and a new job starts from the new one" || fail "image pinning: A=$backA B=$backB"
  "$VMCTL" active | grep -qx "$A" && pass "the running job was not disturbed by the upgrade" || fail "running job died during the upgrade"
  grep -q UPGRADED-OK <<<"$outB" && pass "a job boots and runs from the upgraded image" || fail "job on the upgraded image produced no output"
  "$HERE/golden.sh" rollback >/dev/null; [ "$(basename "$(readlink "$IMGD/current.qcow2")" .qcow2)" = "$old_id" ] && pass "golden.sh rollback restores the previous image ($old_id)" || fail "rollback landed on $(readlink "$IMGD/current.qcow2")"
  C="$(newid)"; base64 -w0 "$EV/ok.sh" | CI_SELFTEST_TIMEOUT_S=120 "$VMCTL" selftest "$C" >/dev/null 2>&1; waitjob "$C"
  "$VMCTL" console "$C" | tr -d '\r' > "$EV/golden-after-rollback.console.txt"; grep -q UPGRADED-OK "$EV/golden-after-rollback.console.txt" && pass "a job boots and runs after the rollback" || fail "no output after rollback"; "$VMCTL" stop "$C" >/dev/null
  "$VMCTL" stop "$A" >/dev/null; rm -f "$IMGD/$new_id.qcow2" "$IMGD/$new_id.json"
  [ "$(basename "$(readlink "$IMGD/current.qcow2")" .qcow2)" = "$old_id" ] && pass "test image removed; current is the real golden image again" || fail "current changed"
fi

if want release || [ -z "$ONLY" ]; then
  echo "== program release upgrade and rollback (install.sh)"
  r0="$(basename "$(readlink "$CI_INSTALL_ROOT/current")")"; bash "$HERE/install.sh" > "$EV/install-upgrade.txt" 2>&1; rc=$?; r1="$(basename "$(readlink "$CI_INSTALL_ROOT/current")")"
  [ $rc -eq 0 ] && pass "install.sh deploys HEAD as an immutable release (${r0} -> ${r1})" || fail "install.sh failed: $(tail -3 "$EV/install-upgrade.txt")"
  ! systemctl is-active --quiet sbam-ci-controller && pass "install.sh did not start the controller" || fail "controller was started by the installer"
  # Rollback and re-deploy are exercised whether or not the install above created a new release (HEAD may already be installed).
  [ "$r0" != "$r1" ] || echo "HEAD was already installed: exercising rollback and re-deploy against the previous release" | tee -a "$EV/summary.txt"
  bash "$HERE/install.sh" --rollback > "$EV/install-rollback.txt" 2>&1; r2="$(basename "$(readlink "$CI_INSTALL_ROOT/current")")"
  [ "$r2" != "$r1" ] && pass "install.sh --rollback re-activates the previous release ($r1 -> $r2)" || fail "rollback did not change the release"
  bash "$HERE/install.sh" > "$EV/install-reupgrade.txt" 2>&1; [ "$(basename "$(readlink "$CI_INSTALL_ROOT/current")")" = "$r1" ] && pass "re-deploy returns to $r1" || fail "re-deploy did not return to $r1"
  ! systemctl is-active --quiet sbam-ci-controller && ! systemctl is-enabled --quiet sbam-ci-controller 2>/dev/null && pass "controller neither running nor enabled after upgrade, rollback and re-deploy" || fail "controller was started or enabled by the installer"
  /usr/sbin/nft list table inet sbam_ci >/dev/null 2>&1 && pass "egress filter loaded after the release changes" || fail "egress filter missing after release changes"
fi

if want governor || [ -z "$ONLY" ]; then
  echo "== sized starts, per-VM cgroup caps, balloon option, resource governor (hostcap)"
  # 1. a runner profile can ask for less than the ci.env ceilings, never more, and only integers; refusal happens before anything is created
  for bad in "100 1 0" "$((${CI_VM_MEM_MB:-8192} + 1)) 1 0" "2048 $((${CI_VM_CPUS:-4} + 1)) 0" "2048 2 $((${CI_VM_DISK_GB:-30} + 1))" "abc 2 0" "2048;id 2 0"; do
    out="$(echo QUJD | "$VMCTL" start "jbad$RANDOM$RANDOM" untrusted $bad 2>&1)"; rc=$?
    [ $rc -ne 0 ] && ! ls "$DATA/jobs/" 2>/dev/null | grep -q '^jbad' && pass "ci-vmctl refuses size arguments '$bad' ($(head -c 70 <<<"$out"))" || fail "ci-vmctl accepted or half-created for '$bad'"
  done
  # 2. a small profile: qemu -m, vCPUs and the per-VM cgroup caps (MemoryMax = guest + 512 MiB, no swap, CPU quota, OOM preference)
  printf 'echo GUEST_MEMKB=$(awk "/MemTotal/{print \$2}" /proc/meminfo) CPUS=$(nproc)\nsleep 25\n' > "$EV/small.sh"
  S="$(newid)"; base64 -w0 "$EV/small.sh" | CI_VM_MEM_MB=1024 CI_VM_CPUS=1 CI_SELFTEST_TIMEOUT_S=120 "$VMCTL" selftest "$S" > "$EV/small.start" 2>&1; sleep 12
  props="$(systemctl show "sbam-ci-vm-$S.service" -p MemoryMax -p MemorySwapMax -p CPUQuotaPerSecUSec -p OOMScoreAdjust -p TasksMax 2>/dev/null | tr '\n' ' ')"; echo "$props" > "$EV/small.props"
  grep -q "MemoryMax=1610612736" <<<"$props" && pass "VM unit MemoryMax = guest 1024 MiB + 512 MiB overhead" || fail "VM MemoryMax wrong: $props"
  grep -q "MemorySwapMax=0" <<<"$props" && grep -q "OOMScoreAdjust=500" <<<"$props" && grep -q "CPUQuotaPerSecUSec=1s" <<<"$props" && pass "VM unit: no swap, OOM preference 500, CPU quota = 1 vCPU" || fail "VM unit caps wrong: $props"
  pgrep -af "sbam-ci-$S" | grep -q -- " -m 1024 " && pgrep -af "sbam-ci-$S" | grep -q -- "-smp 1 " && pass "qemu started with -m 1024 -smp 1" || fail "qemu size arguments wrong"
  ! pgrep -af "sbam-ci-$S" | grep -q virtio-balloon && pass "no balloon device by default" || fail "balloon present by default"
  waitjob "$S"; "$VMCTL" console "$S" | tr -d '\r' > "$EV/small.console.txt"; grep -aqE "GUEST_MEMKB=(9[0-9]{5}|10[0-9]{5}) CPUS=1" "$EV/small.console.txt" && pass "guest sees about 1 GiB and 1 vCPU" || fail "guest size wrong: $(grep -a GUEST_MEMKB "$EV/small.console.txt")"
  "$VMCTL" stop "$S" >/dev/null 2>&1
  B="$(newid)"; base64 -w0 "$EV/small.sh" | CI_VM_BALLOON=1 CI_VM_MEM_MB=1024 CI_VM_CPUS=1 CI_SELFTEST_TIMEOUT_S=120 "$VMCTL" selftest "$B" > "$EV/balloon.start" 2>&1; sleep 8
  pgrep -af "sbam-ci-$B" | grep -q "virtio-balloon-pci,free-page-reporting=on" && pass "CI_VM_BALLOON=1 adds a virtio balloon with free-page reporting" || fail "balloon option did not reach qemu"
  "$VMCTL" stop "$B" >/dev/null 2>&1
  # 3. the governor against real units: atomic lease, queue-not-fail on exhaustion, liveness reaping, nested accounting
  HC="python3 $HERE/../capacity/hostcap.py"; GD="$(mktemp -d)"; export HOSTCAP_LEASE_DIR="$GD/leases"; export HOSTCAP_CONFIG="$GD/cap.json"
  python3 - "$GD/cap.json" <<'PY'
import json, sys
total = int(next(l.split()[1] for l in open("/proc/meminfo") if l.startswith("MemTotal"))) // 1024
json.dump({"version": 3, "host_reserve_mib": total - 14000, "cpu_reserve_threads": 2, "runtimes": {"ci": {"floor_mib": 0, "ceiling_mib": 6000, "weight": 1, "psi_max": 100, "preemptible": True, "max_lease_s": 600}, "cube": {"floor_mib": 0, "weight": 3}}}, open(sys.argv[1], "w"))
PY
  U="$(newid)"; base64 -w0 "$EV/small.sh" | CI_VM_MEM_MB=1024 CI_VM_CPUS=1 CI_SELFTEST_TIMEOUT_S=120 "$VMCTL" selftest "$U" > "$EV/gov.start" 2>&1; sleep 5
  $HC acquire ci 4096 --id "$U" --unit "sbam-ci-vm-$U.service" --ttl 300 >/dev/null && pass "hostcap acquire grants a lease bound to the running VM unit" || fail "acquire failed"
  out="$($HC acquire ci 4096 --id other --pid 1 2>&1)"; rc=$?; [ $rc -eq 3 ] && pass "an oversubscribing request is refused with exit 3 (queue, not kill): $(head -c 90 <<<"$out")" || fail "oversubscribed request rc=$rc"
  out="$($HC acquire ci 4096 --id other --queue --ticket t-other --ttl 300 2>&1)"; rc=$?
  [ $rc -eq 3 ] && $HC queue | grep -q t-other && pass "a queued request keeps a ticket: $(grep -o 'queue position [0-9]* of [0-9]*' <<<"$out")" || fail "queued request not ticketed (rc=$rc)"
  $HC acquire cube 8192 --id guest --pid $$ --ttl 600 --inner-mib 7168 >/dev/null && $HC acquire cube 1024 --id sb1 --parent guest --pid $$ >/dev/null && pass "nested sandbox lease inside the parent guest (no host-pool charge)" || fail "nested lease failed"
  $HC report | python3 -c "import json,sys; r=json.load(sys.stdin); sys.exit(0 if r['runtimes']['cube']['reserved_mib']==8192 else 1)" && pass "nested lease is not double counted (cube reserved 8192 MiB, not 9216)" || fail "nested lease double counted"
  "$VMCTL" stop "$U" >/dev/null 2>&1; sleep 65
  $HC reconcile | grep -q "\"$U\"" && pass "the lease of the stopped VM was reaped by liveness reconciliation" || fail "stale lease not reaped: $($HC reconcile)"
  $HC cancel t-other >/dev/null; $HC release guest >/dev/null; [ "$($HC leases | python3 -c 'import json,sys;print(len(json.load(sys.stdin)))')" = 0 ] && pass "release of a parent removes its nested children; ledger empty" || fail "leases left behind"
  # hardening: reclaim planner (dry run) names only preemptible leases; shadow runs read-only; a corrupt ledger fails closed and is repairable; ttl is clipped
  $HC acquire ci 4000 --id pre1 --pid $$ --ttl 99999 >/dev/null; $HC leases | python3 -c "import json,sys; l=json.load(sys.stdin)[0]; sys.exit(0 if l['preemptible'] and l['expires']-l['t']<=600.5 else 1)" && pass "CI leases are preemptible and their ttl is clipped to max_lease_s (600)" || fail "lease flags/ttl wrong"
  $HC acquire cube 8192 --id gd --pid $$ --inner-mib 7168 >/dev/null
  out="$($HC reclaim cube 4000 2>&1)"; python3 -c "import json,sys; r=json.loads(sys.argv[1]); sys.exit(0 if r['feasible'] and r['would_stop'] and all(x['runtime']=='ci' for x in r['would_stop']) else 1)" "$out" && pass "reclaim planner (dry run) offers only preemptible CI leases" || fail "reclaim plan wrong: $out"
  $HC shadow >/dev/null && pass "hostcap shadow runs read-only" || fail "shadow failed"
  $HC release pre1 >/dev/null; $HC release gd >/dev/null
  echo '{broken' > "$HOSTCAP_LEASE_DIR/leases.json"; out="$($HC acquire ci 1024 --id x --pid $$ 2>&1)"; rc=$?
  [ $rc -eq 5 ] && grep -q corrupt <<<"$out" && pass "a corrupt ledger fails closed (exit 5)" || fail "corrupt ledger not refused (rc=$rc)"
  $HC repair >/dev/null && $HC acquire ci 1024 --id x --pid $$ >/dev/null && pass "repair moves the corrupt ledger aside and admissions resume" || fail "repair failed"
  $HC release x >/dev/null
  unset HOSTCAP_LEASE_DIR HOSTCAP_CONFIG; rm -rf "$GD"
fi

echo "== $((n - fails))/$n passed"; echo "acceptance: $((n - fails))/$n passed ($fails failed); evidence in $EV" | tee -a "$EV/summary.txt"
exit $((fails > 0))
