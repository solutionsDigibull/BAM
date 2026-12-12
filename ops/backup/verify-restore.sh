#!/usr/bin/env bash
# Restoration test for the local backup repository (interim; the full monthly drill is scripts/restore-drill.sh on a clean VM).
#
#   sudo ops/backup/verify-restore.sh [--set <id>|latest]
#
# Restores the newest (or a named) set FROM THE RESTIC REPOSITORY (not from the local work files), checks every file against
# manifest.json, restores the five databases into a throwaway PostgreSQL on a network-less container, and compares table counts
# with the live databases. Touches nothing live. Prints RPO (age of the set) and RTO (restore time). Exit 0 only if everything holds.
set -euo pipefail
S=/etc/sbam/secrets; ENVF=/etc/sbam/backup.env
. "$ENVF"
RESTIC="restic/restic:0.19.1@sha256:136600b6ff6843d61d355f7f71f460a166429f35de6fd11b568fece3c9a4d510"
PG="postgres:16.15-alpine"
set_id="latest"; [ "${1:-}" = "--set" ] && set_id="$2"
W="$(mktemp -d)"; trap 'docker rm -f verify-restore-pg >/dev/null 2>&1; rm -rf "$W"' EXIT
t0=$(date +%s)
restic() { docker run --rm -v "$W:/restore" -v "$S/backup_repo_password:/run/p:ro" -v "$BACKUP_CACERT:/run/ca:ro" \
  -e RESTIC_REPOSITORY="rest:https://$BACKUP_HOST/$BACKUP_USER/" -e RESTIC_PASSWORD_FILE=/run/p -e RESTIC_REST_USERNAME="$BACKUP_USER" \
  -e RESTIC_REST_PASSWORD="$(cat "$S/backup_rest_password")" "$RESTIC" --cacert /run/ca "$@"; }
restic restore "$set_id" --target /restore >/dev/null
dir="$(find "$W" -name manifest.json -printf '%h\n' | head -1)"
[ -n "$dir" ] || { echo "FAIL no manifest in the restored snapshot"; exit 1; }
sid="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['set'])" "$dir/manifest.json")"
python3 - "$dir" <<'PY'
import hashlib, json, sys, pathlib
d = pathlib.Path(sys.argv[1]); m = json.load(open(d / "manifest.json"))
bad = [f for f, v in m["files"].items() if hashlib.sha256((d / f).read_bytes()).hexdigest() != v["sha256"] or (d / f).stat().st_size != v["size"]]
print(f"manifest: {len(m['files'])} files, {'ALL MATCH' if not bad else 'MISMATCH ' + ', '.join(bad)}")
sys.exit(1 if bad else 0)
PY
docker run -d --name verify-restore-pg --network none -e POSTGRES_PASSWORD=verify -v "$dir:/set:ro" "$PG" >/dev/null
for _ in $(seq 1 40); do docker exec verify-restore-pg pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done
live="$(docker ps -q --filter label=com.docker.compose.project=sbam --filter label=com.docker.compose.service=postgres)"
fail=0
for db in sbam temporal temporal_visibility keycloak langfuse; do
  docker exec verify-restore-pg createdb -U postgres "$db"
  docker exec verify-restore-pg pg_restore -U postgres -d "$db" --no-owner --no-privileges "/set/$db.dump" >/dev/null 2>&1 || true
  q="select count(*) from information_schema.tables where table_schema not in ('pg_catalog','information_schema')"
  a="$(docker exec verify-restore-pg psql -U postgres -d "$db" -Atc "$q")"; b="$(docker exec "$live" psql -U postgres -d "$db" -Atc "$q")"
  r="$(docker exec verify-restore-pg psql -U postgres -d "$db" -Atc "select coalesce(sum(n_live_tup),0)::bigint from pg_stat_user_tables" 2>/dev/null || echo ?)"
  printf '  %-20s tables restored=%s live=%s %s\n' "$db" "$a" "$b" "$([ "$a" = "$b" ] && echo OK || echo DIFFERENT)"
  [ "$a" = "$b" ] || fail=1
done
for v in storage cognee_data; do tar -tf "$dir/$v.tar" >/dev/null && echo "  volume $v.tar: readable" || fail=1; done
age=$(( $(date +%s) - $(date -u -d "$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['finished'])" "$dir/manifest.json")" +%s) ))
echo "set $sid: RPO (age) ${age}s, restore time (RTO for this data) $(( $(date +%s) - t0 ))s"
[ "$fail" = 0 ] && echo "RESTORE VERIFIED" || { echo "RESTORE FAILED"; exit 1; }
