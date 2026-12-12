#!/usr/bin/env bash
# Post-install / post-migration / post-reboot acceptance for the shared CubeSandbox host. Exit 0 only if every check passes.
#
#   ops/cubesandbox/acceptance.sh [--quick] [--e13-1]
#
#   --quick  skip the 36-check security suite (everything else still runs against the real host)
#   --e13-1  also run the E13.1 host acceptance suite (needs the BAM checkout's server/ venv and the MOCK_API_* settings)
#
# Reads /etc/digibull/cubesandbox.env ($CUBESANDBOX_ENV) for addresses and token files, so it checks whatever host it is run
# on after a relocation: nothing here names this server. Run as the service user (it reads the token files).
set -uo pipefail

ENVFILE="${CUBESANDBOX_ENV:-/etc/digibull/cubesandbox.env}"
set -a; [ -r "$ENVFILE" ] && . "$ENVFILE"; set +a
ROOT="${INSTALL_ROOT:-/opt/digibull/cubesandbox}"
HOST_ROOT="${CUBE_HOST_ROOT:-/srv/data/cubesandbox}"
PY="$ROOT/venv/bin/python"; [ -x "$PY" ] || PY=python3
TOOLS="$ROOT/current/compose/sandbox-host"
quick=0; e131=0
for a in "$@"; do case "$a" in --quick) quick=1 ;; --e13-1) e131=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac; done

fails=0; n=0
check() { # description, command...
  local d="$1"; shift; n=$((n + 1))
  if out="$("$@" 2>&1)"; then printf 'PASS  %s\n' "$d"; else printf 'FAIL  %s\n' "$d"; printf '%s\n' "$out" | tail -4 | sed 's/^/        /'; fails=$((fails + 1)); fi
}
tok() { cat "$1"; }
curl_ok() { curl -fsS -m 10 -o /dev/null "$@"; }

check "units active: guest, gateway, evidence" bash -c 'for u in cubesandbox-guest cubesandbox-gateway cubesandbox-egress; do systemctl is-active --quiet $u || { echo "$u is not active"; exit 1; }; done'
check "timers active: host, reconcile, canary" bash -c 'for u in cubesandbox-host cubesandbox-reconcile cubesandbox-canary; do systemctl is-active --quiet $u.timer || { echo "$u.timer is not active"; exit 1; }; done'
check "no failed cubesandbox unit" bash -c 'test -z "$(systemctl --failed --no-legend | grep cubesandbox)"'
check "host preflight (hardware and tools)" "$ROOT/current/scripts/cubesandbox-host.sh" preflight
check "host status: guest, ssh, CubeAPI, template READY and current" "$ROOT/current/scripts/cubesandbox-host.sh" status
check "release manifest is consistent (workers, harness, template)" "$PY" "$ROOT/current/ops/cubesandbox/manifest.py" "$ROOT/current" --host-root "$HOST_ROOT"
check "gateway answers and refuses an unauthenticated call (401)" bash -c "test \"\$(curl -s -o /dev/null -w '%{http_code}' -m 10 '${CUBE_GW:?}/sandboxes')\" = 401"
check "evidence service healthy (capture up, output understood)" curl_ok -H "Authorization: Bearer $(tok "${EGRESS_TOKEN_FILE:?}")" "${EGRESS_URL:?}/healthz"
check "canary: probe -> BLOCK/ALLOW evidence, clean -> empty 200, nothing left alive" env CUBE_TEMPLATE_ALIAS="$(sed -n 's/^ALIAS=//p' "$HOST_ROOT/state/template.env")" "$PY" -W ignore "$TOOLS/canary.py"
if [ -r "${CUBE_DEV_TOKEN_FILE:-/nonexistent}" ]; then
  check "developer path: smoke test with a developer token" env CUBE_API_URL="$CUBE_GW" CUBE_API_KEY="$(tok "$CUBE_DEV_TOKEN_FILE")" CUBE_PROXY_NODE_IP="$CUBE_HOST_IP" CUBE_PROXY_PORT_HTTP="$CUBE_GW_PROXY_PORT" CUBE_TEMPLATE_ALIAS="$(sed -n 's/^ALIAS=//p' "$HOST_ROOT/state/template.env")" "$PY" -W ignore "$TOOLS/dev_smoke.py"
fi
if [ "$quick" = 0 ] && [ -r "${CUBE_DEV_TOKEN_FILE:-/nonexistent}" ] && [ -r "${CUBE_ADMIN_TOKEN_FILE:-/nonexistent}" ]; then
  S="$(dirname "$CUBE_DEV_TOKEN_FILE")"
  check "gateway security suite (36 checks)" env CUBE_GW_HOST="${CUBE_GW_HOST:-$CUBE_HOST_IP}" CUBE_TEMPLATE_ALIAS="$(sed -n 's/^ALIAS=//p' "$HOST_ROOT/state/template.env")" \
    CUBE_TOKEN_DEV_A="$CUBE_DEV_TOKEN_FILE" CUBE_TOKEN_DEV_B="${CUBE_DEV_TOKEN_FILE_B:-$S/dev-b.token}" CUBE_TOKEN_BAM="${CUBE_BAM_TOKEN_FILE:-$S/bam-worker.token}" CUBE_TOKEN_ADMIN="$CUBE_ADMIN_TOKEN_FILE" "$PY" -W ignore "$TOOLS/security_check.py"
fi
if [ "$e131" = 1 ]; then
  check "E13.1 host acceptance suite" bash -c "cd '${CUBE_BAM_ROOT:?}/server' && uv run pytest -m integration tests/integration/test_e13_1_cubesandbox_host.py -q -p no:cacheprovider"
fi

echo; echo "acceptance: $((n - fails))/$n passed"
[ "$fails" -eq 0 ]
