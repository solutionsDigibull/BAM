#!/usr/bin/env bash
# Post-reboot acceptance for the shared testing server: everything BAM, CubeSandbox, the vault, the backups and the other VMs
# need, in dependency order. It EXTENDS the host's own check (digibull-infra/scripts/post-reboot-check.sh: network, DNS, firewall,
# docker root, watchdog, health timer) and calls it first when it is installed. Exit 0 only if every check passes.
#
#   ops/hosted/post-reboot-acceptance.sh [--after-unlock]
#
# Order matters: the secure volume is opened by a person (digibull-unlock-secure), so before that step the vault/stack checks are
# expected to fail closed; run with --after-unlock once it has been done. Read-only: it starts and changes nothing.
set -uo pipefail
after=0; [ "${1:-}" = "--after-unlock" ] && after=1
fails=0; n=0; warns=0
check() { local d="$1"; shift; n=$((n + 1)); if out="$("$@" 2>&1)"; then printf 'PASS  %s\n' "$d"; else printf 'FAIL  %s\n' "$d"; printf '%s\n' "$out" | tail -3 | sed 's/^/        /'; fails=$((fails + 1)); fi; }
note() { printf 'NOTE  %s\n' "$*"; warns=$((warns + 1)); }
active() { for u in "$@"; do systemctl is-active --quiet "$u" || { echo "$u is not active"; return 1; }; done; }

echo "== host (digibull-infra post-reboot-check, if installed)"
[ -x /home/admin/digibull-infra/scripts/post-reboot-check.sh ] && check "host baseline check" /home/admin/digibull-infra/scripts/post-reboot-check.sh || note "digibull-infra/scripts/post-reboot-check.sh not found: baseline skipped"

echo "== remote administration and network"
check "ssh, tailscale, wireguard, firewall, docker, NetworkManager active" active ssh tailscaled wg-quick@wg0 nftables docker NetworkManager
check "tailnet connected (Tailscale reports an address)" bash -c 'tailscale ip -4 | grep -q .'
check "WireGuard hub handshake within 3 minutes" bash -c 'sudo -n wg show wg0 latest-handshakes | awk -v n=$(date +%s) "{ if (n - \$2 < 180) ok=1 } END { exit !ok }"'

echo "== secure volume and vault (manual unlock)"
if [ "$after" = 1 ]; then
  check "LUKS volume open and mounted" findmnt -rn /srv/sbam-secure
  check "OpenBao unsealed and active (health 200)" bash -c 'test "$(curl -s -m 5 -o /dev/null -w "%{http_code}" http://127.0.0.1:8200/v1/sys/health)" = 200'
  check "bam-vault active" active bam-vault
else
  findmnt -rn /srv/sbam-secure >/dev/null && note "secure volume already mounted" || note "secure volume is locked, as designed: run  sudo digibull-unlock-secure  then re-run with --after-unlock"
  check "locked state fails closed: OpenBao container is not running against an empty directory" bash -c 'findmnt -rn /srv/sbam-secure >/dev/null || test "$(docker inspect -f "{{.State.Running}}" bam-openbao 2>/dev/null || echo false)" = false'
fi

echo "== BAM stack"
if [ "$after" = 1 ]; then
  check "bam-stack active" active bam-stack
  check "no BAM container unhealthy or restarting" bash -c 'bad="$(docker ps -a --format "{{.Names}} {{.Status}}" | grep -E "^(sbam|bam)-" | grep -E "unhealthy|Restarting"; true)"; test -z "$bad" || { echo "$bad"; exit 1; }'
  check "API health" curl -fsS -m 10 -o /dev/null http://127.0.0.1:8000/health/ready
  check "web portal serves the login page" curl -fsS -m 10 -o /dev/null http://127.0.0.1:3000/login-fde
  check "public edge serves the portal (Caddy, TLS)" curl -fsS -m 15 -o /dev/null https://bam-test.137.23.52.171.sslip.io/login-fde
  check "Temporal reachable" bash -c 'docker exec sbam-temporal-1 true'
fi
check "edge proxy and imbo running" bash -c 'docker ps --format "{{.Names}}" | grep -qx bam-edge-proxy && docker ps --format "{{.Names}}" | grep -qx imbo'

echo "== CubeSandbox"
if [ -x /opt/digibull/cubesandbox/current/ops/cubesandbox/acceptance.sh ]; then
  check "CubeSandbox acceptance (units, preflight, manifest, gateway, evidence, canary, developer smoke)" /opt/digibull/cubesandbox/current/ops/cubesandbox/acceptance.sh --quick
else
  check "CubeSandbox units active" active cubesandbox-guest cubesandbox-gateway cubesandbox-egress
fi

echo "== backups"
check "backup repository server up and the timers armed" bash -c 'docker ps --format "{{.Names}}" | grep -q rest-server && systemctl is-active --quiet sbam-backup.timer && systemctl is-active --quiet sbam-backup-prune.timer && systemctl is-active --quiet sbam-vault-backup.timer'
check "last BAM backup set OK and younger than 26 h" bash -c 'l="$(sudo -n tail -1 /var/lib/sbam-backup/log.jsonl)"; echo "$l" | grep -q "\"result\": \"OK\"" && test $(( $(date +%s) - $(date -u -d "$(echo "$l" | sed -E "s/.*\"finished\": \"([^\"]+)\".*/\1/")" +%s) )) -lt 93600'

echo "== other workloads"
check "managed VMs: unit active and definitions readable" bash -c 'systemctl is-active --quiet digibull-vms && /usr/local/sbin/digibull-vmctl status >/dev/null'
/usr/local/sbin/digibull-vmctl status 2>/dev/null | sed 's/^/        /'
check "no failed units" bash -c 'test -z "$(systemctl --failed --no-legend)"'

echo; echo "post-reboot acceptance: $((n - fails))/$n checks passed, $warns note(s)"
[ "$fails" -eq 0 ]
