#!/usr/bin/env bash
# Deploys the shared CubeSandbox host from ONE git commit, as an immutable release, so neither a branch switch nor an
# uncommitted edit in the checkout can change what is running or what template gets built.
#
#   sudo ops/cubesandbox/install.sh             deploy HEAD (must be committed and clean in the paths below)
#   sudo ops/cubesandbox/install.sh --check     what would change; changes nothing
#   sudo ops/cubesandbox/install.sh --rollback  re-activate the previous release and restart the services
#
# A release holds, from `git archive HEAD`: the gateway, evidence service, canary and tools (compose/sandbox-host), the host
# script and template builder (scripts/), and everything a template build copies into the VM (harness, contracts, worker
# code, Dockerfile). The services run from it, and `ensure` builds the template from it: the template build hash therefore
# changes only when you deploy, never because a file in the checkout moved.
#
# DEPLOY ORDER (the worker refuses a VM whose template hash differs from its own constant):
#   1. the commit's `TEMPLATE_BUILD_HASH` is current:  python3 scripts/sandbox_template_hash.py check   (update if not)
#   2. rebuild and restart the hosted workers from that commit (compose up -d --build worker-test ...)
#   3. sudo ops/cubesandbox/install.sh    then   scripts/cubesandbox-host.sh unpin   if a hold is set
# Until step 3 the old template stays registered; the new one is built by the next `ensure` (or `template --force`).
#
# Inputs (environment): SERVICE_USER (admin), CUBE_HOST_ROOT (/srv/data/cubesandbox), INSTALL_ROOT (/opt/digibull/cubesandbox),
# CUBESANDBOX_ENV (/etc/digibull/cubesandbox.env). Each release carries release.json (ops/cubesandbox/manifest.py): the commit and
# the template, worker, gateway and evidence versions it needs; a deploy of a commit whose workers and harness disagree is refused.
# Layout: /opt/digibull/cubesandbox/releases/<12 hex of the commit>/ and `current` -> releases/<id>. Secrets are never
# touched; the env file is created from the example only if it does not exist. Idempotent.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
ROOT="${INSTALL_ROOT:-/opt/digibull/cubesandbox}"
UNITDIR=/etc/systemd/system
ENVFILE="${CUBESANDBOX_ENV:-/etc/digibull/cubesandbox.env}"
# Host-specific values are inputs, not edits to the units: the units carry @SERVICE_USER@, @HOST_ROOT@ and
# @INSTALL_ROOT@, substituted here, so the same commit installs on this server, another node or a cloud VM.
SERVICE_USER="${SERVICE_USER:-admin}"
HOST_ROOT="${CUBE_HOST_ROOT:-/srv/data/cubesandbox}"
SDK_VERSION="${CUBESANDBOX_SDK_VERSION:-0.7.3}"   # the SDK the canary and the tools use; the same pin as the developer docs
PATHS=(scripts compose/docker/sandbox-template.Dockerfile compose/sandbox-runner/harness compose/sandbox-host
       server/contracts/sbam_contracts server/workers/sbam_workers ops/cubesandbox)
SERVICES=(cubesandbox-gateway.service cubesandbox-egress.service)
UNITS=(cubesandbox-guest.service cubesandbox-gateway.service cubesandbox-egress.service cubesandbox-host.service
       cubesandbox-host.timer cubesandbox-reconcile.service cubesandbox-reconcile.timer cubesandbox-canary.service
       cubesandbox-canary.timer cubesandbox-metrics.service cubesandbox-metrics.timer)
KEEP=5

die() { echo "install: $*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"
git_() { sudo -u "${SUDO_USER:-$SERVICE_USER}" git -C "$REPO" "$@"; }   # the checkout belongs to the login user

current_id() { [ -L "$ROOT/current" ] && basename "$(readlink "$ROOT/current")" || true; }
previous_id() { ls -1t "$ROOT/releases" 2>/dev/null | grep -vx "$(current_id)" | head -1 || true; }
activate() { ln -sfn "releases/$1" "$ROOT/.current.new" && mv -T "$ROOT/.current.new" "$ROOT/current"; }
restart_services() {
  systemctl daemon-reload
  systemctl restart "${SERVICES[@]}"
  for _ in $(seq 1 15); do
    sleep 1; ok=1
    for s in "${SERVICES[@]}"; do systemctl is-active --quiet "$s" || ok=0; done
    [ "$ok" = 1 ] && return 0
  done
  die "a service did not come back: journalctl -u ${SERVICES[0]} -u ${SERVICES[1]}"
}

case "${1:-}" in
  --check)
    new="$(git_ rev-parse --short=12 HEAD)"
    echo "active release : $(current_id || echo none)"
    echo "HEAD           : $new"
    git_ diff --quiet HEAD -- "${PATHS[@]}" || echo "WARNING: uncommitted changes under the deployed paths: a deploy would be refused"
    [ "$(current_id)" = "$new" ] && echo "nothing to install" || echo "would install $new and restart ${SERVICES[*]}"
    exit 0 ;;
  --rollback)
    prev="$(previous_id)"; [ -n "$prev" ] || die "no earlier release to roll back to"
    echo "rolling back $(current_id) -> $prev"
    activate "$prev"; restart_services; echo "active release: $(current_id)"; exit 0 ;;
  "") ;;
  *) die "unknown option $1" ;;
esac

git_ diff --quiet HEAD -- "${PATHS[@]}" || die "uncommitted changes under: ${PATHS[*]} - commit them first (a release is a commit)"
id="$(git_ rev-parse --short=12 HEAD)"
install -d -m 0755 "$ROOT/releases"
if [ ! -d "$ROOT/releases/$id" ]; then
  tmp="$(mktemp -d "$ROOT/releases/.new.XXXXXX")"; chmod 0755 "$tmp"   # mktemp makes 0700: the services run as admin
  git_ archive --format=tar HEAD "${PATHS[@]}" | tar -x -C "$tmp" --no-same-owner
  chmod -R go+rX,go-w "$tmp"; chown -R root:root "$tmp"
  git_ rev-parse HEAD > "$tmp/SOURCE_COMMIT"
  if ! python3 "$tmp/ops/cubesandbox/manifest.py" "$tmp" --host-root "$HOST_ROOT" --write >/dev/null; then
    python3 "$tmp/ops/cubesandbox/manifest.py" "$tmp" --host-root "$HOST_ROOT" >/dev/null || true
    rm -rf "$tmp"; die "this commit's workers and harness disagree about the template build hash (see INCOMPATIBLE above)"
  fi
  mv -T "$tmp" "$ROOT/releases/$id"
  echo "release $id created ($(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['template_status'])" "$ROOT/releases/$id/release.json"))"
else
  echo "release $id already installed"
fi

if [ ! -x "$ROOT/venv/bin/python" ]; then   # the SDK for the canary and tools: not the BAM checkout's venv
  python3 -m venv "$ROOT/venv" && "$ROOT/venv/bin/pip" install -q "cubesandbox==$SDK_VERSION"
fi
install -d -m 0755 "$(dirname "$ENVFILE")"
if [ ! -e "$ENVFILE" ]; then
  install -m 0640 -o root -g "$SERVICE_USER" "$ROOT/releases/$id/ops/cubesandbox/cubesandbox.env.example" "$ENVFILE"
  echo "created $ENVFILE from the example: review it (it holds no secrets)"
fi

render() { sed -e "s#@SERVICE_USER@#$SERVICE_USER#g; s#@HOST_ROOT@#$HOST_ROOT#g; s#@INSTALL_ROOT@#$ROOT#g" "$1"; }
changed=0
for u in "${UNITS[@]}"; do
  if ! render "$ROOT/releases/$id/ops/cubesandbox/$u" | cmp -s - "$UNITDIR/$u"; then
    render "$ROOT/releases/$id/ops/cubesandbox/$u" > "$UNITDIR/$u"; chmod 0644 "$UNITDIR/$u"; changed=1
  fi
done

was="$(current_id)"
if [ "$was" != "$id" ] || [ "$changed" -eq 1 ]; then
  activate "$id"
  systemctl enable "${UNITS[@]}" >/dev/null 2>&1 || true
  systemctl start cubesandbox-host.timer cubesandbox-reconcile.timer cubesandbox-canary.timer cubesandbox-metrics.timer
  restart_services
  echo "active release: $(current_id) (was ${was:-none})"
else
  echo "already active: $id"
fi

ls -1t "$ROOT/releases" | tail -n +$((KEEP + 1)) | while read -r old; do
  [ "$old" = "$(current_id)" ] || rm -rf "${ROOT:?}/releases/$old"
done
