#!/usr/bin/env bash
# Isolated verification of the HostCap ledger runtime setup (no reboot, nothing under the real /run or /etc is touched).
#   sudo ops/capacity/verify-ledger-lifecycle.sh
# Checks: tmpfiles result (mode/owner/setgid), unit syntax and ordering, init at "boot", missing-directory recovery, stale lease reconciliation,
# fail-closed admission on a missing / corrupt / foreign-boot / operator-held ledger, cross-user sharing through the group.
set -u
[ "$(id -u)" -eq 0 ] || { echo "run as root"; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; HC="$HERE/hostcap.py"; U="$HERE/../ci/units"
T="$(mktemp -d /tmp/hostcap-verify.XXXXXX)"; trap 'rm -rf "$T"' EXIT; chmod 755 "$T"
cp "$HC" "$T/hostcap.py"; cp "$HERE/capacity.shadow.json" "$T/capacity.shadow.json"; chmod 644 "$T/hostcap.py" "$T/capacity.shadow.json"; HC="$T/hostcap.py"; SRC="$HERE"   # users other than the invoker cannot read the checkout
PASS=0; FAIL=0; ok() { PASS=$((PASS+1)); echo "PASS $*"; }; bad() { FAIL=$((FAIL+1)); echo "FAIL $*"; }
chk() { local what="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$what"; else bad "$what"; fi; }
G=sbam-ci-ctl   # an existing real group stands in for digibull-capacity inside the isolated root
mkdir -p "$T/etc"; getent group "$G" > "$T/etc/group"; getent group root >> "$T/etc/group"; getent passwd root > "$T/etc/passwd"
sed "s/digibull-capacity/$G/" "$U/digibull-capacity.tmpfiles" > "$T/cap.conf"
systemd-tmpfiles --root="$T" --create "$T/cap.conf" 2>&1 | head -3
D="$T/run/digibull/capacity"
[ "$(stat -c '%a %U %G' "$D")" = "2775 root $G" ] && ok "tmpfiles: $D is 2775 root:$G (setgid, no write for others)" || bad "tmpfiles mode: $(stat -c '%a %U %G' "$D")"
[ "$(stat -c '%a' "$T/run/digibull")" = "755" ] && ok "tmpfiles: parent 0755" || bad "parent mode"
chk "tmpfiles is idempotent" systemd-tmpfiles --root="$T" --create "$T/cap.conf"
# unit files: render the installer placeholders and let systemd verify syntax and references
for u in hostcap-ledger-init.service hostcap-ledger-init.timer; do sed -e "s#@INSTALL_ROOT@#/opt/digibull/ci#g; s#@CI_CONTROLLER_USER@#$G#g" "$U/$u" > "$T/$u"; done
out="$(systemd-analyze verify "$T/hostcap-ledger-init.service" "$T/hostcap-ledger-init.timer" 2>&1 | grep -v -E 'hostcap.py|ExecStart|not executable|No such file|Command .* is not' || true)"
[ -z "$out" ] && ok "systemd-analyze verify: units parse (service + timer)" || { bad "unit verify: $out"; }
grep -q 'Before=sbam-ci-controller.service' "$T/hostcap-ledger-init.service" && grep -q 'After=.*hostcap-ledger-init.service' "$U/sbam-ci-controller.service" && ok "ordering: tmpfiles -> ledger init -> controller" || bad "ordering"
export HOSTCAP_LEASE_DIR="$D"; export HOSTCAP_CONFIG="$T/capacity.shadow.json"
run() { python3 -I "$HC" "$@"; }
as() { sudo -u "$G" env HOSTCAP_LEASE_DIR="$D" HOSTCAP_CONFIG="$HOSTCAP_CONFIG" python3 -I "$HC" "$@"; }
# 1 boot: directory exists, no state: governed admission refused, init (as the controller user) opens it
as acquire ci 1024 --id j0 --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -eq 3 ] && ok "fresh directory: governed admission refused (rc 3) until initialised" || bad "fresh dir rc=$rc"
as init-ledger --auto >/dev/null 2>&1 && ok "boot init as the controller user (group member)" || bad "boot init"
as acquire ci 1024 --id j1 --pid $$ >/dev/null 2>&1 && ok "after init: governed admission works" || bad "admission after init"
[ "$(stat -c '%a %G' "$D/leases.json")" = "664 $G" ] && ok "ledger files are 0664 and keep the group (shared ledger)" || bad "file mode $(stat -c '%a %G' "$D/leases.json")"
# 2 other users: a user outside the group cannot write the ledger; observers fail OPEN, governed requests fail CLOSED
sudo -u nobody env HOSTCAP_LEASE_DIR="$D" HOSTCAP_CONFIG="$HOSTCAP_CONFIG" python3 -I "$HC" acquire ci 1 --id x --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -eq 5 ] && ok "user outside the group: governed request fails closed (rc 5)" || bad "outsider rc=$rc"
sudo -u nobody env HOSTCAP_LEASE_DIR="$D" HOSTCAP_CONFIG="$HOSTCAP_CONFIG" python3 -I "$HC" acquire devvm 1 --id x --pid $$ --observe >/dev/null 2>&1; rc=$?; [ $rc -eq 0 ] && ok "user outside the group: an observer never blocks its workload (rc 0)" || bad "observer rc=$rc"
# 3 stale lease reconciliation: a lease of a dead process is reaped
python3 - "$D" <<'PY'
import json,sys,time
p=sys.argv[1]+"/leases.json"; rows=json.load(open(p)); rows.append({"id":"dead","runtime":"ci","workload":"ci","mem_mib":512,"cpus":0,"unit":"","pid":999999,"pid_start":1,"t":time.time()-3600,"expires":time.time()+3600})
json.dump(rows,open(p,"w"))
PY
as reconcile 2>&1 | grep -q 'dead' && ok "stale lease of a dead process is reconciled away" || bad "stale reconcile"
as leases | grep -q '"dead"' && bad "dead lease still listed" || ok "dead lease no longer listed"
# 4 missing directory: fail closed, timer-style recovery
rm -rf "$D"
as acquire ci 1024 --id j2 --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -eq 5 ] && ok "missing directory: governed admission fails closed (rc 5)" || bad "missing dir rc=$rc"
as leases >/dev/null 2>&1 && ok "missing directory: read-only commands still work (empty ledger)" || bad "readonly with missing dir"
systemd-tmpfiles --root="$T" --create "$T/cap.conf"; as init-ledger --auto >/dev/null 2>&1; as acquire ci 1024 --id j3 --pid $$ >/dev/null 2>&1 && ok "directory recreated + auto-init: admission recovers" || bad "recovery"
# 5 foreign boot (a persisted copy from before a reboot)
sed -i 's/"boot_id": "[^"]*"/"boot_id": "old-boot"/' "$D/state.json"
as acquire ci 1024 --id j4 --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -eq 3 ] && ok "state from another boot: refused (rc 3)" || bad "foreign boot rc=$rc"
as init-ledger --auto 2>&1 | grep -q 'not initialising automatically' && ok "timer does NOT trust or override a foreign-boot ledger" || bad "auto foreign"
as init-ledger >/dev/null 2>&1; ls "$D" | grep -q 'leases.json.stale-' && ok "operator init moves the stale ledger aside, never reads it" || bad "stale not moved"
# 6 corrupt ledger and operator hold
echo '{broken' > "$D/leases.json"
as acquire ci 1024 --id j5 --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -eq 5 ] && ok "corrupt leases file: fails closed (rc 5)" || bad "corrupt rc=$rc"
as repair >/dev/null 2>&1; as init-ledger --auto >/dev/null 2>&1
as acquire ci 1024 --id j6 --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -ne 0 ] && ok "after repair the timer leaves admission refused (operator hold)" || bad "hold ignored"
as init-ledger >/dev/null 2>&1; as acquire ci 1024 --id j7 --pid $$ >/dev/null 2>&1 && ok "operator init clears the hold" || bad "operator init"
# 6b missing / corrupt capacity configuration: governed requests refused, observers never blocked
sudo -u "$G" env HOSTCAP_LEASE_DIR="$D" HOSTCAP_CONFIG="$T/nope.json" python3 -I "$HC" acquire ci 1 --id c1 --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -eq 5 ] && ok "missing capacity config: governed request refused (rc 5)" || bad "missing config rc=$rc"
echo "{broken" > "$T/bad.json"; chmod 644 "$T/bad.json"
sudo -u "$G" env HOSTCAP_LEASE_DIR="$D" HOSTCAP_CONFIG="$T/bad.json" python3 -I "$HC" acquire ci 1 --id c2 --pid $$ >/dev/null 2>&1; rc=$?; [ $rc -eq 5 ] && ok "corrupt capacity config: governed request refused (rc 5)" || bad "corrupt config rc=$rc"
sudo -u "$G" env HOSTCAP_LEASE_DIR="$D" HOSTCAP_CONFIG="$T/nope.json" python3 -I "$HC" acquire devvm 1 --id c3 --pid $$ --observe >/dev/null 2>&1; rc=$?; [ $rc -eq 0 ] && ok "missing capacity config: an observer is never blocked (rc 0)" || bad "observer config rc=$rc"
# 7 incomplete ledger: an adopted-adapter runtime that runs without a lease
python3 - "$T/capacity.shadow.json" "$T/cfg-adapter.json" <<'PY'
import json,sys
c=json.load(open(sys.argv[1])); c["runtimes"]["devvm"]["adapter"]=True; c["runtimes"]["devvm"].pop("static_mib",None); c["runtimes"]["devvm"]["observe"]={"cgroup":"/sys/fs/cgroup/system.slice"}
json.dump(c,open(sys.argv[2],"w"))
PY
chmod 644 "$T/cfg-adapter.json"
python3 -I "$HC" --config "$T/cfg-adapter.json" report 2>/dev/null | grep -q '"trusted_for_admission": false' && ok "incomplete ledger (adapter runtime running, no lease): report says NOT trusted" || bad "incomplete report"
sudo -u "$G" env HOSTCAP_LEASE_DIR="$D" python3 -I "$HC" --config "$T/cfg-adapter.json" acquire ci 1024 --id j8 --pid $$ 2>&1 | grep -q 'incomplete' && ok "incomplete ledger: CI admission refused with the reason" || bad "incomplete admission"
echo; echo "ledger lifecycle verification: $PASS passed, $FAIL failed"; [ "$FAIL" -eq 0 ]
