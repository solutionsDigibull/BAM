#!/usr/bin/env bash
# Builds, lists and rolls back the golden image every CI job VM starts from (read-only; each job gets a fresh copy-on-write disk).
#
#   sudo ops/ci/golden.sh build [--workflows DIR]   boot a bake VM (same user, slice and egress filter as a job), install, seal, register
#   ops/ci/golden.sh list
#   sudo ops/ci/golden.sh rollback                  make the previous golden image current (running jobs keep theirs)
#
# Contents: Debian 13 (cloud image, sha512 checked), docker.io + buildx, Docker Compose $CI_COMPOSE_VERSION (sha256 checked), the Actions
# runner $CI_RUNNER_VERSION (sha256 from the release API), git/make/build tools/jq, and the digest-pinned scanner and service images the
# workflows use (docker pulls at job time then cost nothing and cannot be redirected). The job user `runner` has passwordless sudo and
# docker: the VM, not the user, is the security boundary. A manifest (versions, hashes) is recorded next to the image.
set -euo pipefail
ENVFILE="${CI_ENV:-/etc/digibull/ci.env}"; set -a; [ -r "$ENVFILE" ] && . "$ENVFILE"; set +a
DATA="${CI_DATA_ROOT:-/srv/data/ci}"; IMG="$DATA/images"; VMUSER="${CI_VM_USER:-sbam-ci-vm}"
BASE="${CI_GUEST_IMAGE:-/srv/data/rehearsal/debian-13-genericcloud-amd64.qcow2}"
RUNNER_V="${CI_RUNNER_VERSION:-2.338.2}"; COMPOSE_V="${CI_COMPOSE_VERSION:-5.8.1}"
BUILDX_V="${CI_BUILDX_VERSION:-0.39.1}"   # docker.io (Debian) ships buildx < 0.17, which `docker compose build` refuses (measured: compose-smoke could not build)
die() { echo "golden: $*" >&2; exit 1; }
current_id() { [ -L "$IMG/current.qcow2" ] && basename "$(readlink "$IMG/current.qcow2")" .qcow2 || true; }

images_from_workflows() { # every digest-pinned image reference the workflows use, plus tag-pinned service images
  local dir="${1:-.github/workflows}"
  { grep -rhoE '[A-Za-z0-9./_-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}' "$dir" 2>/dev/null
    grep -rhoE 'image: [a-z0-9./_-]+:[A-Za-z0-9._-]+$' "$dir" 2>/dev/null | awk '{print $2}'; } | sort -u
}

case "${1:-}" in
list)
  ls -1t "$IMG"/golden-*.json 2>/dev/null | while read -r f; do id="$(basename "$f" .json)"; printf '%s%s  %s\n' "$id" "$([ "$id" = "$(current_id)" ] && echo ' (current)')" "$(python3 -c "import json,sys;m=json.load(open(sys.argv[1]));print(m['built'],'runner',m['runner'],'compose',m['compose'])" "$f")"; done
  ;;
rollback)
  [ "$(id -u)" -eq 0 ] || die "run as root"
  prev="$(ls -1t "$IMG"/golden-*.qcow2 | xargs -n1 basename | sed 's/\.qcow2$//' | grep -vx "$(current_id)" | head -1)"; [ -n "$prev" ] || die "no earlier golden image"
  ln -sfn "$prev.qcow2" "$IMG/.current.new" && mv -T "$IMG/.current.new" "$IMG/current.qcow2"; echo "current golden image: $prev"
  ;;
build)
  [ "$(id -u)" -eq 0 ] || die "run as root"
  [ -r "$BASE" ] || die "base image $BASE not found"
  (cd "$(dirname "$BASE")" && [ -f SHA512SUMS ] && sha512sum --ignore-missing -c SHA512SUMS >/dev/null) || die "base image checksum missing or wrong"
  wf=.github/workflows; [ "${2:-}" = --workflows ] && wf="$3"
  pulls="$(images_from_workflows "$wf" | tr '\n' ' ')"
  asset="actions-runner-linux-x64-$RUNNER_V.tar.gz"
  rsha="$(curl -fsSL "https://api.github.com/repos/actions/runner/releases/tags/v$RUNNER_V" | python3 -c "import json,sys;d=json.load(sys.stdin);print([a['digest'].split(':')[1] for a in d['assets'] if a['name']==sys.argv[1]][0])" "$asset")"
  [ ${#rsha} -eq 64 ] || die "could not read the runner sha256 from the release API"
  csha="$(curl -fsSL "https://github.com/docker/compose/releases/download/v$COMPOSE_V/docker-compose-linux-x86_64.sha256" | cut -d' ' -f1)"
  [ ${#csha} -eq 64 ] || die "could not read the compose sha256"
  bsha="$(curl -fsSL "https://github.com/docker/buildx/releases/download/v$BUILDX_V/checksums.txt" | awk -v f="buildx-v$BUILDX_V.linux-amd64" '{n=$2; sub(/^\*/,"",n)} n==f{print $1}')"
  [ ${#bsha} -eq 64 ] || die "could not read the buildx sha256"
  id="golden-$(date -u +%Y%m%dT%H%M%SZ)"; work="$IMG/build-$id"; install -d -m 0755 "$IMG"; install -d -m 0700 -o "$VMUSER" -g "$VMUSER" "$work"
  # The golden disk must be SMALLER than a job disk: a job disk is an overlay of CI_VM_DISK_GB over this image, and a root partition that runs
  # past the end of the overlay is not found at boot (initramfs: "PARTUUID does not exist"). cloud-init grows the root filesystem to the job's quota.
  GOLD_GB="${CI_GOLDEN_DISK_GB:-16}"; [ "$GOLD_GB" -lt "${CI_VM_DISK_GB:-30}" ] || die "CI_GOLDEN_DISK_GB ($GOLD_GB) must be smaller than CI_VM_DISK_GB (${CI_VM_DISK_GB:-30})"
  qemu-img create -q -f qcow2 -b "$(readlink -f "$BASE")" -F qcow2 "$work/disk.qcow2" "${GOLD_GB}G"
  cat > "$work/user-data" <<UD
#cloud-config
users:
  - {name: runner, uid: 1100, shell: /bin/bash, sudo: "ALL=(ALL) NOPASSWD:ALL", groups: [docker]}
package_update: true
packages: [docker.io, git, libpango-1.0-0, libpangoft2-1.0-0, libharfbuzz-subset0, fonts-noto-core, make, build-essential, curl, jq, ca-certificates, python3, python3-venv, unzip, xz-utils, openssl, gnupg, rsync]
write_files:
  - path: /usr/local/bin/ci-run-job
    permissions: '0755'
    content: |
      #!/bin/bash
      # One ephemeral runner, one job, then power off. The JIT config is single-use and is destroyed before the job's code runs.
      jit="\$(cat /etc/ci/jit)"; shred -u /etc/ci/jit
      cd /opt/runner && su runner -c "./run.sh --jitconfig '\$jit'" || true
      systemctl poweroff
  - path: /etc/systemd/system/ci-job.service
    content: |
      [Unit]
      Description=Ephemeral GitHub Actions runner (one job)
      After=network-online.target docker.service
      [Service]
      Type=simple
      ExecStart=/usr/local/bin/ci-run-job
  - path: /etc/systemd/system/ci-selftest.service
    content: |
      [Unit]
      Description=CI acceptance self-test (not a runner)
      After=network-online.target docker.service
      [Service]
      Type=simple
      ExecStart=/usr/local/bin/ci-run-selftest
runcmd:
  - [bash, -ec, "systemctl enable docker; systemctl disable --now cloud-init-local || true"]
  - [bash, -ec, "curl -fsSL -o /tmp/dc https://github.com/docker/compose/releases/download/v$COMPOSE_V/docker-compose-linux-x86_64; echo '$csha  /tmp/dc' | sha256sum -c -; mkdir -p /usr/local/lib/docker/cli-plugins; install -m 0755 /tmp/dc /usr/local/lib/docker/cli-plugins/docker-compose"]
  - [bash, -ec, "curl -fsSL -o /tmp/bx https://github.com/docker/buildx/releases/download/v$BUILDX_V/buildx-v$BUILDX_V.linux-amd64; echo '$bsha  /tmp/bx' | sha256sum -c -; install -m 0755 /tmp/bx /usr/local/lib/docker/cli-plugins/docker-buildx; rm /tmp/bx"]
  - [bash, -ec, "mkdir -p /opt/runner; cd /opt/runner; curl -fsSL -o r.tgz https://github.com/actions/runner/releases/download/v$RUNNER_V/$asset; echo '$rsha  r.tgz' | sha256sum -c -; tar xzf r.tgz; rm r.tgz; ./bin/installdependencies.sh >/dev/null 2>&1; chown -R runner:runner /opt/runner"]
  - [bash, -ec, "for i in $pulls; do docker pull -q \$i || echo PULL-FAILED \$i; done"]
  - [bash, -ec, "{ echo CI-MANIFEST-BEGIN; echo '{\"runner\":\"$RUNNER_V\",\"runner_sha256\":\"$rsha\",\"compose\":\"$COMPOSE_V\",\"compose_sha256\":\"$csha\",\"buildx\":\"$BUILDX_V\",\"buildx_sha256\":\"$bsha\",\"docker\":\"'\$(docker --version | cut -d' ' -f3 | tr -d ,)'\",\"os\":\"'\$(. /etc/os-release; echo \$PRETTY_NAME)'\",\"kernel\":\"'\$(uname -r)'\",\"images\":\"'\$(docker image ls -q --no-trunc | sort -u | xargs docker image inspect --format '{{join .RepoDigests \",\"}}' | sort -u | tr '\n' ' ')'\"}'; echo CI-MANIFEST-END; } > /dev/ttyS0"]
  - [bash, -ec, "docker image prune -f >/dev/null; apt-get clean; cloud-init clean --logs; sync; systemctl poweroff"]
UD
  printf 'instance-id: %s\nlocal-hostname: ci-golden\n' "$id" > "$work/meta-data"
  cloud-localds "$work/seed.iso" "$work/user-data" "$work/meta-data"; chown "$VMUSER:$VMUSER" "$work"/*; chmod 0600 "$work"/*; : > "$work/console.log"; chown "$VMUSER:$VMUSER" "$work/console.log"
  echo "baking $id (this takes several minutes; console: $work/console.log)"
  systemd-run --quiet --wait --collect --unit "sbam-ci-bake" --slice sbam-ci.slice --uid "$VMUSER" --gid "$VMUSER" -p RuntimeMaxSec=3000 -p SupplementaryGroups=kvm \
    -p ProtectHome=yes -p PrivateTmp=yes -p "ReadWritePaths=$work" \
    qemu-system-x86_64 -name sbam-ci-bake -machine q35,accel=kvm -cpu host -smp "${CI_VM_CPUS:-4}" -m "${CI_VM_MEM_MB:-8192}" -no-user-config -display none -monitor none \
      -serial "file:$work/console.log" -drive "file=$work/disk.qcow2,if=virtio,format=qcow2" -drive "file=$work/seed.iso,if=virtio,format=raw,media=cdrom,readonly=on" \
      -netdev user,id=n0 -device virtio-net-pci,netdev=n0 -device virtio-rng-pci -no-reboot
  sed -n '/CI-MANIFEST-BEGIN/,/CI-MANIFEST-END/p' "$work/console.log" | sed '1d;$d' | tr -d '\r' > "$work/manifest.part" || true
  [ -s "$work/manifest.part" ] || die "bake did not finish (no manifest on the console): see $work/console.log"
  grep -q PULL-FAILED "$work/console.log" && echo "WARNING: some images failed to pull (see console log)"
  qemu-img convert -O qcow2 -c "$work/disk.qcow2" "$IMG/$id.qcow2"      # flatten: the golden image must not depend on the base file
  chmod 0444 "$IMG/$id.qcow2"; sum="$(sha256sum "$IMG/$id.qcow2" | cut -d' ' -f1)"
  python3 - "$work/manifest.part" "$IMG/$id.json" "$sum" "$(sha512sum "$BASE" | cut -c1-32)" "$id" <<'PY'
import json, sys, time
m = json.load(open(sys.argv[1])); m.update(image_sha256=sys.argv[3], base_sha512_prefix=sys.argv[4], id=sys.argv[5], built=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
json.dump(m, open(sys.argv[2], "w"), indent=1)
PY
  ln -sfn "$id.qcow2" "$IMG/.current.new" && mv -T "$IMG/.current.new" "$IMG/current.qcow2"
  tail -c 65536 "$work/console.log" > "$IMG/$id.bake.log" ; rm -rf "$work"
  ls -1t "$IMG"/golden-*.qcow2 | tail -n +4 | while read -r old; do [ "$(basename "$old" .qcow2)" = "$(current_id)" ] || rm -f "$old" "${old%.qcow2}.json" "${old%.qcow2}.bake.log"; done
  echo "golden image $id: $sum"; cat "$IMG/$id.json"
  ;;
*) sed -n 2,13p "$0"; exit 2 ;;
esac
