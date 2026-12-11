#!/usr/bin/env bash
# Installs the shared CI service from ONE git commit as an immutable release (same model as ops/cubesandbox/install.sh).
#
#   sudo ops/ci/install.sh             deploy HEAD (committed and clean under ops/ci)
#   sudo ops/ci/install.sh --check     what would change
#   sudo ops/ci/install.sh --rollback  re-activate the previous release
#
# Creates (idempotently): the two system users, /srv/data/ci/{images,jobs,state,logs,secrets}, /etc/digibull/ci.env (from the example, only
# if absent), the rendered egress filter, a sudoers drop-in that lets the controller user run exactly ci-vmctl, and the systemd units.
# It never writes the GitHub token and never enables or starts the controller or a job: `systemctl enable --now sbam-ci-controller` is an explicit operator step.
# NOTE: ci.env is read by bash AND by systemd EnvironmentFile: no trailing comments, quote values with spaces.
# Inputs (environment, all with defaults from /etc/digibull/ci.env): CI_INSTALL_ROOT, CI_DATA_ROOT, CI_CONTROLLER_USER, CI_VM_USER, CI_DNS_ALLOW.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
ENVFILE="${CI_ENV:-/etc/digibull/ci.env}"; [ -r "$ENVFILE" ] && { set -a; . "$ENVFILE"; set +a; }
ROOT="${CI_INSTALL_ROOT:-/opt/digibull/ci}"; DATA="${CI_DATA_ROOT:-/srv/data/ci}"
CTL="${CI_CONTROLLER_USER:-sbam-ci-ctl}"; VMU="${CI_VM_USER:-sbam-ci-vm}"; DNS="${CI_DNS_ALLOW:-100.100.100.100}"
UNITDIR=/etc/systemd/system; KEEP=5; PATHS=(ops/ci ops/capacity docs/runbooks/ci-runbook.md)
UNITS=(sbam-ci.slice sbam-ci-nft.service sbam-ci-controller.service sbam-ci-gc.service sbam-ci-gc.timer sbam-ci-metrics.service sbam-ci-metrics.timer hostcap-ledger-init.service hostcap-ledger-init.timer)
die() { echo "install: $*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"
git_() { sudo -u "${SUDO_USER:-admin}" git -C "$REPO" "$@"; }
current_id() { [ -L "$ROOT/current" ] && basename "$(readlink "$ROOT/current")" || true; }
previous_id() { ls -1t "$ROOT/releases" 2>/dev/null | grep -vx "$(current_id)" | head -1 || true; }
activate() { ln -sfn "releases/$1" "$ROOT/.current.new" && mv -T "$ROOT/.current.new" "$ROOT/current"; }
restart_all() {
  systemctl daemon-reload; systemctl restart sbam-ci-nft.service
  /usr/sbin/nft list table inet sbam_ci >/dev/null 2>&1 || die "the egress filter did not load (journalctl -u sbam-ci-nft)"
  # Never starts the controller by itself (taking jobs is an explicit operator step); an upgrade or rollback restarts it only if it was running.
  if systemctl is-active --quiet sbam-ci-controller.service; then systemctl restart sbam-ci-controller.service; else echo "controller not running: left stopped (start it with: systemctl start sbam-ci-controller)"; fi
}
case "${1:-}" in
  --check) new="$(git_ rev-parse --short=12 HEAD)"; echo "active: $(current_id || echo none)  HEAD: $new"
           git_ diff --quiet HEAD -- "${PATHS[@]}" || echo "WARNING: uncommitted changes under the deployed paths"; exit 0 ;;
  --rollback) prev="$(previous_id)"; [ -n "$prev" ] || die "no earlier release"; echo "rolling back $(current_id) -> $prev"
              activate "$prev"; restart_all; echo "active: $(current_id)"; exit 0 ;;
  "") ;; *) die "unknown option $1" ;;
esac
git_ diff --quiet HEAD -- "${PATHS[@]}" || die "uncommitted changes under: ${PATHS[*]}"
id="$(git_ rev-parse --short=12 HEAD)"
getent group kvm >/dev/null || die "group kvm missing"
id "$CTL" >/dev/null 2>&1 || useradd --system --home-dir "$DATA/state" --shell /usr/sbin/nologin "$CTL"
id "$VMU" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin --groups kvm "$VMU"
# HostCap ledger group and directory lifecycle (tmpfiles recreates /run/digibull/capacity every boot; sysusers recreates the group membership)
install -d -m 0755 /etc/sysusers.d /etc/tmpfiles.d
install -m 0644 "$HERE/units/digibull-capacity.sysusers" /etc/sysusers.d/digibull-capacity.conf; systemd-sysusers /etc/sysusers.d/digibull-capacity.conf
install -m 0644 "$HERE/units/digibull-capacity.tmpfiles" /etc/tmpfiles.d/digibull-capacity.conf; systemd-tmpfiles --create /etc/tmpfiles.d/digibull-capacity.conf
install -d -m 0755 "$DATA" "$ROOT" "$ROOT/releases"; install -d -m 0750 -o "$CTL" -g "$CTL" "$DATA/state" "$DATA/logs"
install -d -m 0755 -o "$CTL" -g "$CTL" "$DATA/status"; install -d -m 0755 "$DATA/images"; install -d -m 0755 "$DATA/jobs"; install -d -m 0700 -o "$CTL" -g "$CTL" "$DATA/secrets"
chmod 0711 "$DATA" 2>/dev/null || true
if [ ! -d "$ROOT/releases/$id" ]; then
  tmp="$(mktemp -d "$ROOT/releases/.new.XXXXXX")"; chmod 0755 "$tmp"
  git_ archive --format=tar HEAD "${PATHS[@]}" | tar -x -C "$tmp" --no-same-owner
  chown -R root:root "$tmp"; chmod -R go+rX,go-w "$tmp"; cp -a "$tmp/ops/ci/." "$tmp/"; git_ rev-parse HEAD > "$tmp/SOURCE_COMMIT"
  sed -e "s#@CI_VM_USER@#$VMU#g; s#@CI_DNS_ALLOW4@#$(echo "$DNS" | sed 's/ /, /g')#g" "$tmp/ci-egress.nft" > "$tmp/ci-egress.rendered.nft"
  /usr/sbin/nft -c -f "$tmp/ci-egress.rendered.nft" || { rm -rf "$tmp"; die "the rendered egress filter does not parse"; }
  mv -T "$tmp" "$ROOT/releases/$id"; echo "release $id created"
else echo "release $id already installed"; fi
install -d -m 0755 "$(dirname "$ENVFILE")"
[ -e "$ENVFILE" ] || { install -m 0644 "$ROOT/releases/$id/ci.env.example" "$ENVFILE"; echo "created $ENVFILE from the example: review it (no secrets in it)"; }
PROFILES="$(dirname "$ENVFILE")/ci-profiles.json"
[ -e "$PROFILES" ] || { install -m 0644 "$ROOT/releases/$id/ci-profiles.example.json" "$PROFILES"; echo "created $PROFILES (provisional runner profiles); enabled only when ci.env sets CI_PROFILES_FILE"; }
set -a; . "$ENVFILE"; set +a
echo "$CTL ALL=(root) NOPASSWD: $ROOT/current/ci-vmctl start *, $ROOT/current/ci-vmctl stop *, $ROOT/current/ci-vmctl active, $ROOT/current/ci-vmctl gc" > /etc/sudoers.d/sbam-ci.new
chmod 0440 /etc/sudoers.d/sbam-ci.new; visudo -cf /etc/sudoers.d/sbam-ci.new >/dev/null || { rm -f /etc/sudoers.d/sbam-ci.new; die "sudoers drop-in invalid"; }
mv /etc/sudoers.d/sbam-ci.new /etc/sudoers.d/sbam-ci
render() { sed -e "s#@INSTALL_ROOT@#$ROOT#g; s#@CI_DATA_ROOT@#$DATA#g; s#@CI_ENV@#$ENVFILE#g; s#@CI_CONTROLLER_USER@#$CTL#g; s#@CI_METRICS_USER@#${CI_METRICS_USER:-admin}#g; s#@CI_TOKEN_FILE@#${CI_TOKEN_FILE:-$DATA/secrets/github.token}#g; s#@CI_SLICE_CPU_WEIGHT@#${CI_SLICE_CPU_WEIGHT:-20}#g; s#@CI_SLICE_IO_WEIGHT@#${CI_SLICE_IO_WEIGHT:-20}#g; s#@CI_SLICE_MEM_MAX_MB@#${CI_SLICE_MEM_MAX_MB:-10240}#g; s#@CI_SLICE_MEM_HIGH_MB@#$(( ${CI_SLICE_MEM_MAX_MB:-10240} * ${CI_SLICE_MEM_HIGH_PCT:-90} / 100 ))#g; s#@CI_SLICE_IO_LINE@#${CI_SLICE_IO_WRITE_MAX:+IOWriteBandwidthMax=$DATA $CI_SLICE_IO_WRITE_MAX}#g" "$1"; }
for u in "${UNITS[@]}"; do render "$ROOT/releases/$id/units/$u" | cmp -s - "$UNITDIR/$u" || { render "$ROOT/releases/$id/units/$u" > "$UNITDIR/$u"; chmod 0644 "$UNITDIR/$u"; }; done
was="$(current_id)"; activate "$id"
systemctl enable sbam-ci-nft.service sbam-ci-gc.timer sbam-ci-metrics.timer hostcap-ledger-init.timer >/dev/null 2>&1
# The controller is deliberately NOT enabled here: it would start by itself after a reboot and take jobs. Activation is an explicit step: systemctl enable --now sbam-ci-controller
restart_all; systemctl start sbam-ci-gc.timer sbam-ci-metrics.timer hostcap-ledger-init.timer
echo "active release: $(current_id) (was ${was:-none})"
ls -1t "$ROOT/releases" | tail -n +$((KEEP + 1)) | while read -r old; do [ "$old" = "$(current_id)" ] || rm -rf "${ROOT:?}/releases/$old"; done
