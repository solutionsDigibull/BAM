#!/usr/bin/env bash
# Disposable REAL stack for browser acceptance: Keycloak 26.8 (project realm + seed + two extra test
# accounts), the SBAM API on a scratch database of an OWNED PostgreSQL, and the production Next
# (standalone) build. Local only; synthetic generated credentials; private ports; nothing published.
#
#   scripts/e2e/real_stack.sh up          build the web app, start everything, seed it
#   scripts/e2e/real_stack.sh run         run the fast real-browser specs against it
#   scripts/e2e/real_stack.sh run-all     also the 5-minute silent refresh and the Keycloak-down journey
#   scripts/e2e/real_stack.sh restart-api kill+respawn only the API, same persisted WORKSPACE_CONTEXT_KEY
#                             (AUTH-01 restart-persistence proof; Keycloak/Postgres/web untouched)
#   scripts/e2e/real_stack.sh down        stop and remove everything it started
#
# Optional environment: PG_SOCKET, PG_CONTAINER, PG_ADMIN_DB (which owned PostgreSQL to use),
# SESSION_ENFORCEMENT=on (server-side idle/absolute session limits, off in a development API).
#
# Prerequisites (this script checks them, it installs nothing):
#   * Docker; an owned PostgreSQL with its Unix socket at $PG_SOCKET, user harness_owner, database
#     labcontrol, marker `bam.fixed_login_fixture='owned-9adc59'` (see the DBA fixture notes);
#   * Node 22 on PATH (client build) and `uv` with the server environment synced offline.
#
# Run it with output redirected to a file (`... up >up.log 2>&1`), NOT piped into tail/head: the
# servers it starts in the background would keep the pipe open and the pipeline would never end.
#
# Honest limits: the API runs with DB routing OFF here (one owner login), so this exercises the
# application and identity path, NOT fixed-LOGIN routing; that is proven by the PG suites.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STATE="${E2E_STATE:-/tmp/bam-e2e}"
PG_SOCKET="${PG_SOCKET:-/tmp/bam-q-9adc59-socket}"
KC_PORT="${KC_PORT:-18080}" API_PORT="${API_PORT:-18000}" WEB_PORT="${WEB_PORT:-3917}"
KC_IMAGE="quay.io/keycloak/keycloak:26.8.0@sha256:b0f60d489d51c5d113390bdf5461d4c06e6051be026c05549f2e1e10ec352bcc"
DB="${E2E_DB:-e2e_ws}" KC_NAME="${KC_NAME:-bam-e2e-kc}"
TENANT_A=6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11 TENANT_B=8d2b9c4e-5f60-4a18-b3c7-2e9d4f1a6c22

die() { echo "real_stack: $*" >&2; exit 1; }
listener_pid() { ss -ltnp 2>/dev/null | grep ":$1 " | sed -E 's/.*pid=([0-9]+).*/\1/' | head -1; }

secrets() {
  mkdir -p "$STATE"; chmod 700 "$STATE"
  [ -f "$STATE/env" ] || {
    printf 'KC_ADMIN_PW=%s\nSEED_PW=%s\nAUTH_SECRET=%s\nWS_KEY=%s\n' "$(openssl rand -hex 12)" \
      "Aa1!$(openssl rand -hex 10)" "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" >"$STATE/env"
    chmod 600 "$STATE/env"
  }
  # shellcheck disable=SC1091
  . "$STATE/env"
}

kcadm() { docker exec -e KCPW="$KC_ADMIN_PW" "$KC_NAME" bash -c "/opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 --realm master --user admin --password \"\$KCPW\" >/dev/null 2>&1; /opt/keycloak/bin/kcadm.sh $*"; }

# Kills any API process already on $API_PORT and starts a fresh one from $STATE/env's WS_KEY (never
# regenerated here: `secrets` only ever writes that file once). Shared by `up` (first boot) and
# `restart-api` (AUTH-01: proves the signing key survives an API process restart -- a real restart
# of the same uvicorn process the e2e `workspace.spec.ts` restart-persistence test drives).
start_api() {
  [ -n "$(listener_pid "$API_PORT")" ] && kill "$(listener_pid "$API_PORT")" || true
  for _ in $(seq 1 20); do [ -z "$(listener_pid "$API_PORT")" ] && break; sleep 0.5; done
  (cd "$ROOT/server" && DATABASE_URL="postgresql+psycopg://harness_owner@/$DB?host=$PG_SOCKET" \
    TEMPORAL_HOST=127.0.0.1:1 KEYCLOAK_ISSUER="http://localhost:$KC_PORT/realms/bullm" \
    KEYCLOAK_AUDIENCE=sbam-api STORAGE_ROOT="$STATE/storage" SBAM_ENV=development \
    SESSION_ENFORCEMENT="${SESSION_ENFORCEMENT:-auto}" \
    WORKSPACE_CONTEXT_KEY="$WS_KEY" PYTHONPATH="$PWD/api:$PWD/contracts:$PWD/workers" \
    setsid nohup uv run --offline python -m uvicorn sbam_api.main:create_app --factory \
      --host 127.0.0.1 --port "$API_PORT" >>"$STATE/api.log" 2>&1 </dev/null & disown)
  for _ in $(seq 1 40); do curl -fs -o /dev/null "http://127.0.0.1:$API_PORT/health/live" && break; sleep 1; done
}

restart_api() {
  secrets  # loads the EXISTING $STATE/env (WS_KEY unchanged); never regenerates it
  mkdir -p "$STATE/storage"
  start_api
  echo "real stack: api restarted on the same persisted WORKSPACE_CONTEXT_KEY (:$API_PORT)"
}

up() {
  command -v docker >/dev/null || die "docker missing"
  [ -S "$PG_SOCKET/.s.PGSQL.5432" ] || die "owned PostgreSQL socket not found at $PG_SOCKET"
  secrets
  local kc="$ROOT/compose/keycloak"
  docker rm -f "$KC_NAME" >/dev/null 2>&1 || true
  docker run -d --name "$KC_NAME" --memory 1400m --cpus 2 -p "127.0.0.1:$KC_PORT:8080" \
    -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD="$KC_ADMIN_PW" \
    -e KC_HEALTH_ENABLED=true -e "KC_HOSTNAME=http://localhost:$KC_PORT" \
    -e KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true -e SEED_USER_PASSWORD="$SEED_PW" -e "WEB_PORT=$WEB_PORT" \
    -v "$kc/realm-bullm.json:/opt/keycloak/data/import/realm-bullm.json:ro" \
    -v "$kc/themes/bullm:/opt/keycloak/themes/bullm:ro" -v "$kc/seed.sh:/seed.sh:ro" \
    "$KC_IMAGE" start-dev --import-realm >/dev/null
  for _ in $(seq 1 90); do
    curl -fs "http://127.0.0.1:$KC_PORT/realms/bullm/.well-known/openid-configuration" >/dev/null 2>&1 && break
    sleep 2
  done
  docker exec -e KC_URL=http://localhost:8080 -e KEYCLOAK_ADMIN_PASSWORD="$KC_ADMIN_PW" \
    -e SEED_USER_PASSWORD="$SEED_PW" -e "WEB_PORT=$WEB_PORT" -e "API_PORT=$API_PORT" "$KC_NAME" bash /seed.sh >/dev/null
  # two extra accounts: ws-multi (BOTH portal roles in Keycloak, in both organizations) and ws-none
  # (a role but no BAM membership)
  kcadm "create users -r bullm -s username=ws-multi -s email=ws-multi@sbam.test -s emailVerified=true -s enabled=true -s firstName=ws -s lastName=Multi" >/dev/null
  kcadm "create users -r bullm -s username=ws-none -s email=ws-none@sbam.test -s emailVerified=true -s enabled=true -s firstName=ws -s lastName=None" >/dev/null
  for u in ws-multi ws-none; do kcadm "set-password -r bullm --username $u --new-password '$SEED_PW'" >/dev/null; done
  kcadm "add-roles -r bullm --uusername ws-multi --rolename sbam-admin --rolename sbam-fde" >/dev/null
  kcadm "add-roles -r bullm --uusername ws-none --rolename sbam-fde" >/dev/null
  for alias in $TENANT_A $TENANT_B; do
    oid=$(kcadm "get organizations -r bullm -q max=1000 --fields id,alias --format csv --noquotes" | grep ",$alias\$" | cut -d, -f1)
    uid=$(kcadm "get users -r bullm -q username=ws-multi -q exact=true --fields id --format csv --noquotes")
    kcadm "create organizations/$oid/members -r bullm -b '\"$uid\"'" >/dev/null
  done
  : >"$STATE/ids.txt"
  for u in admin-a fde-a1 fde-a2 admin-b fde-b1 fde-ab ws-multi ws-none super-admin; do
    echo "$u $(kcadm "get users -r bullm -q username=$u -q exact=true --fields id --format csv --noquotes")" >>"$STATE/ids.txt"
  done

  # BAM side: scratch database at head + memberships. ws-multi is admin in A but ONLY fde in B.
  docker exec "${PG_CONTAINER:-bam-impl-pg}" psql -U harness_owner "${PG_ADMIN_DB:-labcontrol}" -qc "drop database if exists $DB WITH (FORCE)" -c "create database $DB" >/dev/null
  (cd "$ROOT/server" && DATABASE_URL="postgresql+psycopg://harness_owner@/$DB?host=$PG_SOCKET" \
    PYTHONPATH="$PWD/api:$PWD/contracts:$PWD/workers" uv run --offline python - <<PY
import uuid, psycopg
from alembic import command
from sbam_api.db.migrate import config
cfg = config(); cfg.set_main_option("sqlalchemy.url", "postgresql+psycopg://harness_owner@/$DB?host=$PG_SOCKET")
command.upgrade(cfg, "head")
ids = dict(l.split() for l in open("$STATE/ids.txt") if len(l.split()) == 2)
A, B = "$TENANT_A", "$TENANT_B"
rows = [(A,"admin-a",["sbam-admin"],None),(A,"fde-a1",["sbam-fde"],None),(A,"fde-a2",["sbam-fde"],None),
        (A,"fde-ab",["sbam-fde"],None),(A,"ws-multi",["sbam-admin"],None),(B,"admin-b",["sbam-admin"],None),
        (B,"fde-b1",["sbam-fde"],None),(B,"fde-ab",["sbam-fde"],str(uuid.uuid4())),
        (B,"ws-multi",["sbam-fde"],str(uuid.uuid4()))]
with psycopg.connect("host=$PG_SOCKET user=harness_owner dbname=$DB", autocommit=True) as c:
    for t, n in ((A, "Tenant A"), (B, "Tenant B")):
        c.execute("INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1) ON CONFLICT DO NOTHING", (t, n))
    for t, u, roles, uid in rows:
        c.execute("INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,%s,'ACTIVE',1) ON CONFLICT DO NOTHING",
                  (uid or ids[u], t, ids[u], f"{u}@sbam.test", roles))
PY
  )

  mkdir -p "$STATE/storage"
  start_api
  (cd "$ROOT/client" && npx next build >"$STATE/web-build.log" 2>&1 && \
    rm -rf .next/standalone/.next/static && cp -r .next/static .next/standalone/.next/static)
  [ -n "$(listener_pid "$WEB_PORT")" ] && kill "$(listener_pid "$WEB_PORT")" || true
  (cd "$ROOT/client/.next/standalone" && AUTH_SECRET="$AUTH_SECRET" AUTH_URL="http://localhost:$WEB_PORT" \
    AUTH_TRUST_HOST=true KEYCLOAK_ISSUER="http://localhost:$KC_PORT/realms/bullm" \
    SBAM_API_URL="http://127.0.0.1:$API_PORT" WORKSPACE_SELECTION=on NODE_ENV=production \
    PORT="$WEB_PORT" HOSTNAME=127.0.0.1 setsid nohup node server.js >"$STATE/web.log" 2>&1 </dev/null & disown)
  for _ in $(seq 1 40); do curl -fs -o /dev/null "http://127.0.0.1:$WEB_PORT/login" && break; sleep 1; done
  echo "real stack up: web http://localhost:$WEB_PORT  api :$API_PORT  keycloak :$KC_PORT  (credentials in $STATE/env)"
}

run() { # fast journeys (the 5-minute silent refresh and the Keycloak-down test excluded)
  secrets
  (cd "$ROOT/client" && E2E_BASE_URL="http://localhost:$WEB_PORT" E2E_KEYCLOAK=1 \
    E2E_SEED_PASSWORD="$SEED_PW" E2E_KEYCLOAK_URL="http://localhost:$KC_PORT" \
    E2E_PG_CONTAINER="${PG_CONTAINER:-bam-impl-pg}" E2E_PG_DB="$DB" \
    npx playwright test e2e/keycloak.spec.ts e2e/workspace.spec.ts e2e/session-lifecycle.spec.ts --project=keycloak --workers=1 \
      --reporter=list -g '^(?!.*(e2_5_t07|e2_5_t08))')
}

run_all() { # everything, including the ~5 min silent refresh and stopping/starting Keycloak
  secrets
  (cd "$ROOT/client" && E2E_BASE_URL="http://localhost:$WEB_PORT" E2E_KEYCLOAK=1 E2E_SLOW=1 \
    E2E_KEYCLOAK_CONTAINER="$KC_NAME" E2E_SEED_PASSWORD="$SEED_PW" \
    E2E_KEYCLOAK_URL="http://localhost:$KC_PORT" \
    E2E_PG_CONTAINER="${PG_CONTAINER:-bam-impl-pg}" E2E_PG_DB="$DB" \
    npx playwright test e2e/keycloak.spec.ts e2e/workspace.spec.ts e2e/session-lifecycle.spec.ts --project=keycloak --workers=1 \
      --reporter=list)
}

down() {
  for port in "$WEB_PORT" "$API_PORT"; do pid=$(listener_pid "$port"); [ -n "$pid" ] && kill "$pid" || true; done
  docker rm -fv "$KC_NAME" >/dev/null 2>&1 || true
  docker exec "${PG_CONTAINER:-bam-impl-pg}" psql -U harness_owner "${PG_ADMIN_DB:-labcontrol}" -qc "drop database if exists $DB WITH (FORCE)" >/dev/null 2>&1 || true
  echo "real stack down (state kept in $STATE; delete it to discard the synthetic credentials)"
}

case "${1:-}" in up) up ;; run) run ;; run-all) run_all ;; restart-api) restart_api ;; down) down ;; *) die "usage: $0 up|run|run-all|restart-api|down" ;; esac
