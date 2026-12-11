#!/usr/bin/env bash
# Builds a CANDIDATE golden image with a baked, lockfile-keyed dependency cache (uv wheels, pnpm store, toolchains). It never becomes `current`:
# `sudo ops/ci/golden-deps.sh build <repo-dir>` registers golden-<ts>-deps; promote it with the usual `ln` only after the lifecycle benchmark
# (docs/ci-cache-design.md) shows a net gain. Benchmarks boot it through PROFILE_GOLDEN=<id> (selftest mode only; `start` always uses current).
#
# Security (see the design doc): the cache is built ONLY from lockfiles of a ref the operator names, by this script, before any job exists; jobs get a
# fresh copy-on-write disk, so nothing a job writes can reach the next job; cache contents are content-addressed and re-verified by uv/pnpm against
# the lockfile hashes, so a poisoned entry cannot satisfy a lock; no token, git credential or environment of the controller is ever in the bake VM
# (it has the same egress filter-free user-net as the base bake, and a public clone only). A lockfile change simply misses the cache.
set -euo pipefail
ENVFILE="${CI_ENV:-/etc/digibull/ci.env}"; set -a; [ -r "$ENVFILE" ] && . "$ENVFILE"; set +a
DATA="${CI_DATA_ROOT:-/srv/data/ci}"; IMG="$DATA/images"; VMUSER="${CI_VM_USER:-sbam-ci-vm}"
die() { echo "golden-deps: $*" >&2; exit 1; }
[ "${1:-}" = build ] || { sed -n 2,4p "$0"; exit 2; }
[ "$(id -u)" -eq 0 ] || die "run as root"
repo="${2:?repo dir (a checkout whose lockfiles define the cache)}"; [ -f "$repo/server/uv.lock" ] && [ -f "$repo/client/pnpm-lock.yaml" ] || die "no lockfiles in $repo"
ref="$(git -C "$repo" rev-parse HEAD)"; uvlock="$(sha256sum "$repo/server/uv.lock" | cut -c1-64)"; pnlock="$(sha256sum "$repo/client/pnpm-lock.yaml" | cut -c1-64)"
node_major="$(tr -dc 0-9 < "$repo/client/.nvmrc" | head -c 3)"; pnpm_v="$(python3 -c "import json;print(json.load(open('$repo/client/package.json'))['packageManager'].split('@')[1])")"
cur="$(readlink -f "$IMG/current.qcow2")"; [ -r "$cur" ] || die "no current golden image"
id="golden-$(date -u +%Y%m%dT%H%M%SZ)-deps"; work="$IMG/build-$id"; install -d -m 0700 -o "$VMUSER" -g "$VMUSER" "$work"
qemu-img create -q -f qcow2 -b "$cur" -F qcow2 "$work/disk.qcow2" "${CI_GOLDEN_DISK_GB:-16}G"
# the lockfiles travel to the VM in the seed (small); the repo itself is cloned there from the public remote at the SAME ref
cat > "$work/user-data" <<UD
#cloud-config
write_files:
  - path: /usr/local/bin/ci-bake-deps
    permissions: '0755'
    content: |
      #!/bin/bash
      set -e
      export HOME=/home/runner PATH=/home/runner/.local/bin:/home/runner/node/bin:\$PATH
      cd \$HOME
      curl -LsSf https://astral.sh/uv/install.sh | sh
      f=\$(curl -fsSL https://nodejs.org/dist/latest-v$node_major.x/SHASUMS256.txt | awk '/linux-x64.tar.xz/{print \$2}')
      mkdir -p node; curl -fsSL https://nodejs.org/dist/latest-v$node_major.x/\$f | tar -xJ -C node --strip-components=1
      npm install -g --prefix \$HOME/node pnpm@$pnpm_v
      git clone -q https://github.com/solutionsDigibull/BAM.git repo; cd repo; git checkout -q $ref
      make install
      cd ..; rm -rf repo
runcmd:
  - [bash, -c, "su runner -c /usr/local/bin/ci-bake-deps || echo DEPS-BAKE-FAILED"]
  - [bash, -ec, "echo CI-DEPS-BEGIN; du -sm /home/runner/.cache/uv /home/runner/.local/share/pnpm /home/runner/node 2>/dev/null; echo CI-DEPS-END; apt-get clean; cloud-init clean --logs; sync; systemctl poweroff"]
UD
printf 'instance-id: %s\nlocal-hostname: ci-golden\n' "$id" > "$work/meta-data"
cloud-localds "$work/seed.iso" "$work/user-data" "$work/meta-data"; chown "$VMUSER:$VMUSER" "$work"/*; chmod 0600 "$work"/*; : > "$work/console.log"; chown "$VMUSER:$VMUSER" "$work/console.log"
echo "baking $id from $ref (console: $work/console.log)"
t0=$(date +%s)
systemd-run --quiet --wait --collect --unit "sbam-ci-bake" --slice sbam-ci.slice --uid "$VMUSER" --gid "$VMUSER" -p RuntimeMaxSec=2400 -p SupplementaryGroups=kvm \
  -p ProtectHome=yes -p PrivateTmp=yes -p "ReadWritePaths=$work" \
  qemu-system-x86_64 -name sbam-ci-bake -machine q35,accel=kvm -cpu host -smp 4 -m 8192 -no-user-config -display none -monitor none \
    -serial "file:$work/console.log" -drive "file=$work/disk.qcow2,if=virtio,format=qcow2" -drive "file=$work/seed.iso,if=virtio,format=raw,media=cdrom,readonly=on" \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 -device virtio-rng-pci -no-reboot
bake_s=$(( $(date +%s) - t0 ))
grep -q DEPS-BAKE-FAILED "$work/console.log" && die "dependency install failed in the bake VM: $work/console.log"
grep -q CI-DEPS-END "$work/console.log" || die "bake did not finish: $work/console.log"
qemu-img convert -O qcow2 -c "$work/disk.qcow2" "$IMG/$id.qcow2"; chmod 0444 "$IMG/$id.qcow2"; sum="$(sha256sum "$IMG/$id.qcow2" | cut -d' ' -f1)"
python3 - "$IMG/$id.json" "$id" "$ref" "$uvlock" "$pnlock" "$node_major" "$pnpm_v" "$sum" "$(basename "$cur" .qcow2)" "$bake_s" "$(uname -m)" "$(du -b "$cur" | cut -f1)" "$(du -b "$IMG/$id.qcow2" | cut -f1)" <<'PY'
import hashlib, json, sys, time
a = sys.argv
key = hashlib.sha256("|".join([a[4], a[5], a[6], a[7], a[11]]).encode()).hexdigest()
json.dump(dict(id=a[2], kind="deps-candidate", repo_ref=a[3], uv_lock_sha256=a[4], pnpm_lock_sha256=a[5], node_major=a[6], pnpm=a[7], arch=a[11], cache_key=key,
               image_sha256=a[8], parent=a[9], bake_seconds=int(a[10]), parent_bytes=int(a[12]), image_bytes=int(a[13]), built=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
          open(a[1], "w"), indent=1)
PY
tail -c 65536 "$work/console.log" > "$IMG/$id.bake.log"; rm -rf "$work"; cat "$IMG/$id.json"
