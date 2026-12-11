#!/usr/bin/env bash
# CubeSandbox on this server: one local KVM guest (the upstream dev-env QEMU guest) runs CubeSandbox, and the
# sandbox template for the pinned skill-runtime image is built inside that guest. Runbook:
# docs/runbooks/cubesandbox-local-host.md. Decision record: docs/adr/0023-sandbox-adapter.md.
#
#   cubesandbox-host.sh preflight    read-only: does this machine have what the host needs (KVM, CPU, RAM, disk, tools, ports)
#   cubesandbox-host.sh status       read-only: what is running and healthy (default)
#   cubesandbox-host.sh ensure       what the timer runs: starts only what is missing, then stops
#   cubesandbox-host.sh bootstrap    once: create the guest SSH key and install it in the guest
#   cubesandbox-host.sh start|stop   boot or power off the guest (stop never kills QEMU)
#   cubesandbox-host.sh install      install CubeSandbox in the guest (skipped when cubemastercli exists)
#   cubesandbox-host.sh template     build and register the template for SKILL_RUNTIME_IMAGE (skipped when current)
#   cubesandbox-host.sh rollback [ID]  move the alias back to an earlier build (newest un-aliased one by default) and pin it
#   cubesandbox-host.sh unpin        let ensure build and register templates again
#   --channel NAME --image REF       with template/rollback/unpin/status: a second, independent runtime (own state)
#
# Settings: $CUBESANDBOX_ENV (default /etc/digibull/cubesandbox.env); names and defaults in
# ops/cubesandbox/cubesandbox.env.example. Secrets are never printed. Exit 0 means healthy.
set -euo pipefail

CONF="${CUBESANDBOX_ENV:-/etc/digibull/cubesandbox.env}"
if [ -r "$CONF" ]; then set -a; . "$CONF"; set +a; fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${CUBE_HOST_ROOT:=/srv/data/cubesandbox}"
: "${CUBE_DEVENV_DIR:=$HOME/cubesandbox-host/src/CubeSandbox/dev-env}"
: "${CUBE_BAM_ROOT:=$ROOT}"
: "${CUBE_SSH_PORT:=10022}"
: "${CUBE_API_PORT:=13000}"
: "${CUBE_PROXY_PORT:=28080}"
: "${CUBE_WEB_PORT:=12088}"
: "${CUBE_TLS_PORT:=11443}"
: "${CUBE_BIND_ADDR:=127.0.0.1}"
: "${CUBE_VM_MEMORY_MB:=8192}"
: "${CUBE_VM_CPUS:=4}"
: "${CUBE_GUEST_USER:=opencloudos}"
: "${CUBE_GUEST_PASSWORD:=opencloudos}"   # dev-env default; used once, by bootstrap only
: "${SKILL_RUNTIME_IMAGE:=skill-runtime:local}"

WORK="$CUBE_HOST_ROOT/.workdir"            # dev-env WORK_DIR: qcow2 disk, qemu.pid, serial log
STATE="$CUBE_HOST_ROOT/state"              # host-side record: known_hosts, template.env
# A second, independently versioned runtime (e.g. a developer's dependencies, another digest) is built with
# CUBE_CHANNEL=<name> SKILL_RUNTIME_IMAGE=<image>: its own state and pin files, so the default channel (the
# one hosted BAM runs on) is never rebuilt, pinned or rolled back by it. The alias still comes from the digest.
CHANNEL="${CUBE_CHANNEL:-}"
TPL_ENV="$STATE/template${CHANNEL:+.$CHANNEL}.env"
TPL_PIN="$STATE/template${CHANNEL:+.$CHANNEL}.pin"
KEY="$HOME/.ssh/cubesandbox_guest_ed25519"
GUEST_BAM="/home/$CUBE_GUEST_USER/bam-template"
# sudo in the guest resets PATH and drops /usr/local/bin, where the one-click install puts cubemastercli.
GUEST_SUDO_PATH="PATH=/usr/local/bin:/usr/bin:/bin"
ALIAS_PREFIX="sbam-rt-"
SSH_OPTS=(-p "$CUBE_SSH_PORT" -i "$KEY" -o BatchMode=yes -o ConnectTimeout=10
          -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$STATE/known_hosts")

log() { printf '%s cubesandbox-host: %s\n' "$(date -u +%FT%TZ)" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

guest_pid() { cat "$WORK/qemu.pid" 2>/dev/null || true; }
guest_up() {
  local pid; pid="$(guest_pid)"
  # A reused pid is not the guest: the QEMU command line names this guest's disk under $WORK.
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -qF "$WORK"
}
ssh_ok()  { [ -r "$KEY" ] && ssh "${SSH_OPTS[@]}" "$CUBE_GUEST_USER@127.0.0.1" true 2>/dev/null; }
ssh_port_open() { (exec 3<>"/dev/tcp/127.0.0.1/$CUBE_SSH_PORT") 2>/dev/null; }
api_ok()  { curl -fsS -m 5 "http://127.0.0.1:$CUBE_API_PORT/health" 2>/dev/null | grep -q '"status":"ok"'; }
gssh()    { ssh "${SSH_OPTS[@]}" "$CUBE_GUEST_USER@127.0.0.1" "$@"; }

wait_for() { # seconds, label, command...
  local secs="$1" what="$2"; shift 2
  local i
  for ((i = 0; i < secs; i += 5)); do
    if "$@"; then return 0; fi
    sleep 5
  done
  die "$what did not answer within ${secs}s"
}

host_image_id() { docker image inspect --format '{{.Id}}' "$SKILL_RUNTIME_IMAGE" 2>/dev/null || true; }
template_hash() { python3 -I "$CUBE_BAM_ROOT/scripts/sandbox_template_hash.py" hash; }
alias_for() { # runtime image id -> alias; the channel (if any) is part of it, as in sbam_contracts.sandbox.channel_alias
  local hex="${1#sha256:}"
  if [ -n "$CHANNEL" ]; then printf '%s%s-%s' "$ALIAS_PREFIX" "$CHANNEL" "${hex:0:$((56 - ${#CHANNEL} - 1))}"
  else printf '%s%s' "$ALIAS_PREFIX" "${hex:0:56}"; fi
}

bootstrap() {
  [ -d "$CUBE_DEVENV_DIR" ] || die "dev-env not found at $CUBE_DEVENV_DIR (see the runbook, step 1)"
  mkdir -p "$STATE" "$WORK"; chmod 700 "$STATE"
  if [ ! -f "$KEY" ]; then
    ssh-keygen -q -t ed25519 -N '' -C cubesandbox-host -f "$KEY"
    log "created $KEY"
  fi
  if ssh_ok; then log "key already accepted by the guest"; return 0; fi
  # The dev-env password is only needed for this one login; the askpass helper is removed at once.
  local askpass="$WORK/.askpass"
  umask 077
  printf '#!/bin/sh\nprintf "%%s\\n" "$CUBE_GUEST_PASSWORD_FOR_ASKPASS"\n' > "$askpass"
  chmod 700 "$askpass"
  CUBE_GUEST_PASSWORD_FOR_ASKPASS="$CUBE_GUEST_PASSWORD" SSH_ASKPASS="$askpass" SSH_ASKPASS_REQUIRE=force \
    setsid ssh -p "$CUBE_SSH_PORT" -o PubkeyAuthentication=no -o StrictHostKeyChecking=accept-new \
      -o "UserKnownHostsFile=$STATE/known_hosts" "$CUBE_GUEST_USER@127.0.0.1" \
      'mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys' \
    < "$KEY.pub" || { rm -f "$askpass"; die "could not install the key in the guest (is the guest running?)"; }
  rm -f "$askpass"
  ssh_ok || die "key installed but the guest still refuses it"
  log "guest accepts the key; password login is no longer needed"
}

start() {
  if guest_up; then log "guest already running (pid $(guest_pid))"; return 0; fi
  [ -e /dev/kvm ] || die "/dev/kvm is missing: the host has no KVM"
  [ -d "$CUBE_DEVENV_DIR" ] || die "dev-env not found at $CUBE_DEVENV_DIR"
  ls "$WORK"/*.qcow2 >/dev/null 2>&1 || die "no guest disk in $WORK: run create_vm.sh once (runbook, step 1)"
  # SSH is forwarded by run_vm.sh itself (SSH_PORT); EXTRA_FORWARDS takes only the CubeSandbox ports.
  local extra="$CUBE_API_PORT:3000 $CUBE_PROXY_PORT:80 $CUBE_WEB_PORT:12088 $CUBE_TLS_PORT:443"
  log "booting guest: ${CUBE_VM_CPUS} vCPU, ${CUBE_VM_MEMORY_MB} MB, forwards bound to $CUBE_BIND_ADDR"
  ( cd "$CUBE_DEVENV_DIR" && env WORK_DIR="$WORK" VM_BACKGROUND=1 VM_CPUS="$CUBE_VM_CPUS" \
      VM_MEMORY_MB="$CUBE_VM_MEMORY_MB" SSH_PORT="$CUBE_SSH_PORT" EXTRA_BIND="$CUBE_BIND_ADDR" \
      EXTRA_FORWARDS="$extra" ./run_vm.sh ) >/dev/null
  wait_for 240 "guest sshd" ssh_port_open   # key auth comes later, with bootstrap
  log "guest booted (CubeSandbox is installed and checked by install)"
}

stop() {
  guest_up || { log "guest not running"; return 0; }
  # Clean shutdown only: the dev-env warns that killing QEMU can corrupt the guest disk.
  gssh 'sudo systemctl poweroff' >/dev/null 2>&1 || true
  local i pid; pid="$(guest_pid)"
  for ((i = 0; i < 120; i += 5)); do
    kill -0 "$pid" 2>/dev/null || { log "guest powered off"; return 0; }
    sleep 5
  done
  die "guest still running after 120s; it is not killed automatically. Check the serial log in $WORK"
}

install() {
  guest_up || die "guest is not running: start first"
  if gssh 'command -v cubemastercli >/dev/null 2>&1 || test -x /usr/local/bin/cubemastercli'; then
    log "CubeSandbox already installed in the guest"
    return 0
  fi
  local src="$CUBE_DEVENV_DIR/../deploy/one-click/online-install.sh"
  [ -r "$src" ] || die "installer not found at $src (is the upstream checkout complete?)"
  log "installing CubeSandbox in the guest with the installer of the pinned checkout (takes a long time)"
  gssh 'cat > /tmp/online-install.sh' < "$src"
  gssh 'sudo bash /tmp/online-install.sh' || die "CubeSandbox installer failed; see its output above"
  wait_for 180 "CubeAPI after install" api_ok
}

template() {
  api_ok || die "CubeAPI is not answering: start and install first"
  if [ -r "$TPL_PIN" ] && [ "${1:-}" != "--force" ]; then
    log "template alias is pinned to $(sed -n 's/^PINNED=//p' "$TPL_PIN") (rollback); 'unpin' resumes builds"
    return 0
  fi
  local id want alias
  id="$(host_image_id)"
  [ -n "$id" ] || die "$SKILL_RUNTIME_IMAGE is not on this host: run 'make runtime-registry' in $CUBE_BAM_ROOT"
  want="$(template_hash)"
  alias="$(alias_for "$id")"
  if template_current "$id" "$want"; then
    log "template $alias is READY and built from build hash ${want:0:19}..."
    return 0
  fi
  log "building template $alias (build hash ${want:0:19}...)"

  # 1. the runtime image, by id, unless the guest already has it
  # docker in the guest needs root: the login user is not in the docker group.
  if [ "$(gssh "sudo docker image inspect --format '{{.Id}}' $id 2>/dev/null" || true)" != "$id" ]; then
    log "copying the runtime image into the guest"
    docker save "$id" | gssh 'sudo docker load -q' >/dev/null
  fi
  # A bare sha256 id is not a reliable FROM for the build: give the guest copy the same tag the host uses.
  gssh "sudo docker tag $id $SKILL_RUNTIME_IMAGE"
  # 2. the repo subset sandbox-template.sh reads (the same paths the script tars), into the guest
  tar -C "$CUBE_BAM_ROOT" --exclude='__pycache__' --exclude='*.pyc' -cf - \
      scripts compose/docker/sandbox-template.Dockerfile compose/sandbox-runner/harness \
      server/contracts/sbam_contracts server/workers/sbam_workers \
    | gssh "sudo rm -rf '$GUEST_BAM' && mkdir -p '$GUEST_BAM' && tar -C '$GUEST_BAM' -xf -"
  # 3. the registry CubeMaster pulls from (the guest's own, loopback only)
  gssh 'sudo sh -c "docker inspect -f {{.State.Running}} sbam-registry 2>/dev/null | grep -q true || { docker rm -f sbam-registry >/dev/null 2>&1; docker run -d --name sbam-registry --restart=always -p 127.0.0.1:5000:5000 registry:2 >/dev/null; }"'
  # 4. build and register in the guest; sandbox-template.sh is idempotent and moves the alias only on success
  gssh "sudo env $GUEST_SUDO_PATH sh -c 'cd $GUEST_BAM && SKILL_RUNTIME_IMAGE=$SKILL_RUNTIME_IMAGE SBAM_TEMPLATE_CHANNEL=$CHANNEL bash scripts/sandbox-template.sh --runtime-image $SKILL_RUNTIME_IMAGE'" \
    || die "sandbox-template.sh failed in the guest; the alias was not moved"
  mkdir -p "$STATE"
  printf 'ALIAS=%s\nBUILD_HASH=%s\n' "$alias" "$want" > "$TPL_ENV"
  template_current "$id" "$want" || die "template registered but not READY: check 'cubemastercli tpl list' in the guest"
  log "template $alias registered"
}

template_current() { # runtime image id, build hash
  local alias; alias="$(alias_for "$1")"
  [ -r "$TPL_ENV" ] || return 1
  grep -qxF "ALIAS=$alias" "$TPL_ENV" && grep -qxF "BUILD_HASH=$2" "$TPL_ENV" || return 1
  gssh "sudo env $GUEST_SUDO_PATH cubemastercli tpl list 2>/dev/null" | awk -v a="$alias" '$2==a && $3=="READY" {f=1} END {exit !f}'
}

rollback() {
  api_ok || die "CubeAPI is not answering"
  local id="${1:-}" id_img alias hex
  id_img="$(host_image_id)"; [ -n "$id_img" ] || die "$SKILL_RUNTIME_IMAGE is not on this host"
  alias="$(alias_for "$id_img")"; hex="${alias#"$ALIAS_PREFIX"}"
  if [ -z "$id" ]; then
    # newest READY build of this runtime that no longer holds the alias (the one the last rebuild replaced)
    id="$(gssh "sudo env $GUEST_SUDO_PATH cubemastercli tpl list 2>/dev/null" \
      | awk -v h="$hex" '$2=="-" && $3=="READY" && index($0, "skill-runtime-vm:" h) {print $5, $1}' \
      | sort | tail -1 | awk '{print $2}')"
  fi
  [ -n "$id" ] || die "no earlier build of this runtime to roll back to"
  gssh "sudo env $GUEST_SUDO_PATH cubemastercli tpl set-alias --template-id '$id' --alias '$alias'" >/dev/null \
    || die "could not move the alias to $id"
  mkdir -p "$STATE"; printf 'PINNED=%s\nALIAS=%s\n' "$id" "$alias" > "$TPL_PIN"
  log "alias $alias now points at $id and is pinned: ensure will not rebuild it. 'unpin' resumes automatic builds"
}

unpin() {
  rm -f "$TPL_PIN" "$TPL_ENV"
  log "unpinned: the next ensure checks the build hash and rebuilds if it differs"
}

status() {
  local rc=0 id alias
  if guest_up; then log "guest       running (pid $(guest_pid))"; else log "guest       DOWN"; rc=1; fi
  if ssh_ok; then log "ssh         ok (key)"; else log "ssh         no key or no answer (run bootstrap)"; rc=1; fi
  if api_ok; then log "cubeapi     ok on 127.0.0.1:$CUBE_API_PORT"; else log "cubeapi     not answering"; rc=1; fi
  id="$(host_image_id)"
  if [ -n "$id" ]; then
    alias="$(alias_for "$id")"
    log "runtime     $SKILL_RUNTIME_IMAGE = ${id:0:19}..., alias $alias"
    if api_ok && ssh_ok && template_current "$id" "$(template_hash)"; then
      log "template    READY, current build hash"
    else
      log "template    not current (ensure or template will build it)"; rc=1
    fi
  else
    log "runtime     $SKILL_RUNTIME_IMAGE not built on this host"; rc=1
  fi
  return "$rc"
}

ensure() {
  if ! guest_up; then start; fi
  if ! ssh_ok; then die "guest is up but the key is not accepted: run bootstrap"; fi
  install
  template
  status
}

# Options for template/rollback/unpin/status: --channel NAME (own state and pin files) and --image REF (the
# runtime image to build from). They win over the environment file, which is sourced first.
CMD="${1:-status}"; [ $# -gt 0 ] && shift
POS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --channel) CHANNEL="${2:?--channel needs a name}"; shift 2 ;;
    --image)   SKILL_RUNTIME_IMAGE="${2:?--image needs a reference}"; shift 2 ;;
    *)         POS+=("$1"); shift ;;
  esac
done
case "$CHANNEL" in *[!A-Za-z0-9_-]*) die "channel may contain letters, digits, - and _ only" ;; esac
TPL_ENV="$STATE/template${CHANNEL:+.$CHANNEL}.env"
TPL_PIN="$STATE/template${CHANNEL:+.$CHANNEL}.pin"

# Hardware and environment this host needs, checked before anything is installed: for a new node, a dedicated machine or a
# cloud VM. FAIL = cannot work, WARN = works with a caveat. Exit 1 on any FAIL. Read-only.
preflight() {
  local fail=0 ok=0
  pf() { printf '  %-5s %s\n' "$1" "$2"; case "$1" in FAIL) fail=1 ;; esac; }
  echo "CubeSandbox host preflight (guest: ${CUBE_VM_CPUS} vCPU, ${CUBE_VM_MEMORY_MB} MiB; root: $CUBE_HOST_ROOT)"
  if [ -e /dev/kvm ] && [ -r /dev/kvm ] && [ -w /dev/kvm ]; then pf PASS "/dev/kvm is usable by $(id -un)"
  elif [ -e /dev/kvm ]; then pf FAIL "/dev/kvm exists but $(id -un) cannot open it (add the user to the kvm group)"
  else pf FAIL "no /dev/kvm: hardware virtualisation is off or this is a VM without nested virtualisation (cloud: pick a bare-metal or nested-capable type)"; fi
  if grep -qE '\b(vmx|svm)\b' /proc/cpuinfo; then pf PASS "CPU virtualisation flag present ($(grep -m1 -oE '\b(vmx|svm)\b' /proc/cpuinfo))"
  else pf FAIL "no vmx/svm flag in /proc/cpuinfo"; fi
  if [ "$(systemd-detect-virt 2>/dev/null || true)" != none ]; then
    for n in /sys/module/kvm_intel/parameters/nested /sys/module/kvm_amd/parameters/nested; do
      [ -r "$n" ] && { case "$(cat "$n")" in Y|1) pf PASS "running under $(systemd-detect-virt): nested KVM is enabled" ;; *) pf FAIL "running under $(systemd-detect-virt) without nested KVM" ;; esac; }
    done
    pf WARN "this host is itself a VM: CubeSandbox is then nested twice (the guest runs inside it); expect lower I/O performance"
  else pf PASS "bare metal (the CubeSandbox guest is the only nesting level)"; fi
  local threads mem_free disk_free
  threads="$(nproc)"; mem_free="$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)"
  [ "$threads" -ge $((CUBE_VM_CPUS + 2)) ] && pf PASS "$threads CPU threads for a ${CUBE_VM_CPUS} vCPU guest" || pf WARN "only $threads CPU threads for a ${CUBE_VM_CPUS} vCPU guest: the host itself will be starved under load"
  [ "$mem_free" -ge $((CUBE_VM_MEMORY_MB + 4096)) ] && pf PASS "${mem_free} MiB available for a ${CUBE_VM_MEMORY_MB} MiB guest" || pf FAIL "${mem_free} MiB available, the guest needs ${CUBE_VM_MEMORY_MB} MiB plus 4 GiB for the host"
  mkdir -p "$CUBE_HOST_ROOT" 2>/dev/null || true
  disk_free="$(df -Pm "$CUBE_HOST_ROOT" 2>/dev/null | awk 'NR==2 {print $4}')"
  [ "${disk_free:-0}" -ge 61440 ] && pf PASS "$((disk_free / 1024)) GiB free under $CUBE_HOST_ROOT (guest image 13 GB, grows with templates; plan for 60 GiB)" || pf FAIL "${disk_free:-0} MiB free under $CUBE_HOST_ROOT: need 60 GiB"
  for c in qemu-system-x86_64 qemu-img ssh curl docker python3 xfsprogs; do
    [ "$c" = xfsprogs ] && continue
    command -v "$c" >/dev/null 2>&1 && pf PASS "$c present" || pf FAIL "$c is missing"
  done
  [ -d "$CUBE_DEVENV_DIR" ] && pf PASS "upstream dev-env at $CUBE_DEVENV_DIR (commit $(git -C "$CUBE_DEVENV_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown))" || pf FAIL "upstream CubeSandbox checkout missing at $CUBE_DEVENV_DIR (the runbook, step 1)"
  for port in "$CUBE_API_PORT" "$CUBE_PROXY_PORT" "$CUBE_SSH_PORT" "$CUBE_WEB_PORT" "$CUBE_TLS_PORT"; do
    if guest_up; then break; fi
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ":$port$" && pf FAIL "port $port is already in use" || ok=$((ok + 1))
  done
  [ "$ok" -ge 1 ] && pf PASS "loopback ports $CUBE_API_PORT/$CUBE_PROXY_PORT/$CUBE_SSH_PORT/$CUBE_WEB_PORT/$CUBE_TLS_PORT are free (or the guest is up)"
  [ -r /etc/digibull/cubesandbox.env ] && pf PASS "settings file present" || pf WARN "no /etc/digibull/cubesandbox.env (defaults apply)"
  [ "$fail" -eq 0 ] && echo "preflight: PASS" || echo "preflight: FAIL"
  return "$fail"
}

case "$CMD" in
  preflight) preflight ;;
  status)    status ;;
  ensure)    ensure ;;
  bootstrap) bootstrap ;;
  start)     start ;;
  stop)      stop ;;
  install)   install ;;
  template)  template "${POS[0]:-}" ;;
  rollback)  rollback "${POS[0]:-}" ;;
  unpin)     unpin ;;
  -h|--help) sed -n '2,21p' "$0" ;;
  *) die "unknown command: $CMD (preflight|status|ensure|bootstrap|start|stop|install|template|rollback|unpin)" ;;
esac
