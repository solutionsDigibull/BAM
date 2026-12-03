#!/usr/bin/env bash
# Installs the shared CubeSandbox service programs as an immutable release and points the systemd units at it, so a
# git checkout (or a branch switch) can never change what is running. Re-run it to upgrade; --rollback to go back.
#
#   sudo ops/cubesandbox/install.sh             install this checkout's programs as a new release and activate it
#   sudo ops/cubesandbox/install.sh --check     print what would change; change nothing
#   sudo ops/cubesandbox/install.sh --rollback  re-activate the previous release and restart the services
#
# Layout: /opt/digibull/cubesandbox/releases/<12 hex of the files' sha256>/  and  .../current -> releases/<id>
# The guest and host-ensure units still run scripts/cubesandbox-host.sh from the BAM checkout, because building a
# template needs the repo (harness, worker code, Dockerfile); CUBE_BAM_ROOT in /etc/digibull/cubesandbox.env names it.
# Secrets are never touched: the env file is created from the example only if it does not exist, and tokens stay in
# $CUBE_HOST_ROOT/secrets (mode 0700). Idempotent.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
ROOT=/opt/digibull/cubesandbox
UNITDIR=/etc/systemd/system
ENVFILE=/etc/digibull/cubesandbox.env
PROGRAMS=(cube_gateway.py cube_keys.py egress_service.py dev_smoke.py loadtest.py security_check.py canary.py)
SERVICES=(cubesandbox-gateway.service cubesandbox-egress.service)
UNITS=(cubesandbox-guest.service cubesandbox-gateway.service cubesandbox-egress.service cubesandbox-host.service
       cubesandbox-host.timer cubesandbox-reconcile.service cubesandbox-reconcile.timer cubesandbox-canary.service
       cubesandbox-canary.timer)
KEEP=5

die() { echo "install: $*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"

release_id() {
  local f
  for f in "${PROGRAMS[@]}"; do cat "$REPO/compose/sandbox-host/$f"; done | sha256sum | cut -c1-12
}
current_id() { [ -L "$ROOT/current" ] && basename "$(readlink "$ROOT/current")" || true; }
previous_id() { # newest release that is not the current one
  ls -1t "$ROOT/releases" 2>/dev/null | grep -vx "$(current_id)" | head -1 || true
}
activate() { # release id
  ln -sfn "releases/$1" "$ROOT/.current.new" && mv -T "$ROOT/.current.new" "$ROOT/current"
}
restart_services() {
  systemctl daemon-reload
  systemctl restart "${SERVICES[@]}"
  sleep 2
  for s in "${SERVICES[@]}"; do systemctl is-active --quiet "$s" || die "$s did not come back: journalctl -u $s"; done
}

case "${1:-}" in
  --check)
    new="$(release_id)"
    echo "current release : ${ROOT}/current -> $(current_id || echo none)"
    echo "this checkout   : $new"
    [ "$(current_id)" = "$new" ] && echo "nothing to install" || echo "would install $new and restart ${SERVICES[*]}"
    exit 0 ;;
  --rollback)
    prev="$(previous_id)"; [ -n "$prev" ] || die "no earlier release to roll back to"
    echo "rolling back $(current_id) -> $prev"
    activate "$prev"; restart_services; echo "active release: $(current_id)"; exit 0 ;;
  "") ;;
  *) die "unknown option $1" ;;
esac

id="$(release_id)"
install -d -m 0755 "$ROOT/releases"
if [ ! -d "$ROOT/releases/$id" ]; then
  tmp="$(mktemp -d "$ROOT/releases/.new.XXXXXX")"; chmod 0755 "$tmp"   # mktemp makes 0700: the services run as admin
  for f in "${PROGRAMS[@]}"; do install -m 0755 -o root -g root "$REPO/compose/sandbox-host/$f" "$tmp/$f"; done
  git -C "$REPO" rev-parse HEAD > "$tmp/SOURCE_COMMIT" 2>/dev/null || echo unknown > "$tmp/SOURCE_COMMIT"
  mv -T "$tmp" "$ROOT/releases/$id"
  echo "release $id created"
else
  echo "release $id already installed"
fi

install -d -m 0755 "$(dirname "$ENVFILE")"
if [ ! -e "$ENVFILE" ]; then
  install -m 0640 -o root -g admin "$REPO/ops/cubesandbox/cubesandbox.env.example" "$ENVFILE"
  echo "created $ENVFILE from the example: review it (it holds no secrets)"
fi

changed=0
for u in "${UNITS[@]}"; do
  if ! cmp -s "$REPO/ops/cubesandbox/$u" "$UNITDIR/$u"; then install -m 0644 "$REPO/ops/cubesandbox/$u" "$UNITDIR/$u"; changed=1; fi
done

was="$(current_id)"
if [ "$was" != "$id" ] || [ "$changed" -eq 1 ]; then
  activate "$id"
  systemctl enable "${UNITS[@]}" >/dev/null 2>&1 || true
  systemctl start cubesandbox-host.timer cubesandbox-reconcile.timer cubesandbox-canary.timer
  restart_services
  echo "active release: $(current_id) (was ${was:-none})"
else
  echo "already active: $id"
fi

# keep the newest $KEEP releases, never the active one
ls -1t "$ROOT/releases" | tail -n +$((KEEP + 1)) | while read -r old; do
  [ "$old" = "$(current_id)" ] || rm -rf "${ROOT:?}/releases/$old"
done
