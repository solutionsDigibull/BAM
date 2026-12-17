#!/usr/bin/env bash
# Disposable ROUTING-ON real stack (owned, local only): real Keycloak 26.8, PostgreSQL 16 with TCP
# scram password auth, the full fixed-LOGIN routing substrate (central authority + restrictive RLS +
# per-tenant READ/COMMAND/PRIVATE restricted LOGIN principals), and the BAM API running with
# DB_ROUTING=on and SESSION_ENFORCEMENT=on. Synthetic users/tenants/credentials. Nothing published.
#
#   scripts/e2e/routing_stack.sh up      start pg + provision + keycloak + seed + api (routing on)
#   scripts/e2e/routing_stack.sh token USER   print an access token (auth-code+PKCE, carries auth_time)
#   scripts/e2e/routing_stack.sh down    stop and remove everything it started
#
# CANDIDATE MODE (disposable, local): CANDIDATE_REF=<commit-ish> scripts/e2e/routing_stack.sh up
#   exports EXACTLY that commit (`git archive`: code, migrations, scripts, realm config) into $STATE/candidate-src and runs the API from it,
#   so the stack under test is the reviewed commit, not whatever the working tree holds. The invitation link base is the REAL variable the
#   application reads, SBAM_INVITATION_ACCEPT_URL (invitations/config.py), set to the web acceptance route on WEB_PORT (3917):
#   http://127.0.0.1:3917/accept-invitation. SMTP_SINK_PORT (default 1025; the tester's Mailpit/sink) is exported as SBAM_SMTP_* for a
#   worker/relay run; this stack starts no Temporal worker, so a sink only receives mail when a relay is run against it. The web build
#   (Auth.js/Next.js on WEB_PORT) belongs to the frontend track and is not started here.
#
# Resource limits: pg 1.5G/3cpu, keycloak 1.4G/2cpu. Reuses the pulled quay.io keycloak image and the
# postgres:16.15-alpine image. The Auth.js/Next.js BFF is a separate layer (see real_stack.sh); this
# proves the API<->central-authority<->restricted-LOGIN<->PostgreSQL routing-ON path with real tokens.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MAIN_ROOT="$ROOT"
STATE="${ROUTING_STATE:-/tmp/bam-routing}"
PG_NAME=bam-routing-pg KC_NAME=bam-routing-kc
PG_PORT="${PG_PORT:-15432}" KC_PORT="${KC_PORT:-18080}" API_PORT="${API_PORT:-18000}" WEB_PORT="${WEB_PORT:-3917}"
PG_PW="${PG_PW:-ownerpw}"
KC_IMAGE="quay.io/keycloak/keycloak:26.8.0"
PG_IMAGE="postgres:16.15-alpine"
TENANT_A=6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11 TENANT_B=8d2b9c4e-5f60-4a18-b3c7-2e9d4f1a6c22
ISSUER="http://localhost:$KC_PORT/realms/bullm"
VENV="$MAIN_ROOT/server/.venv/bin/python"
SMTP_SINK_PORT="${SMTP_SINK_PORT:-1025}"
ACCEPT_URL="${SBAM_INVITATION_ACCEPT_URL:-http://127.0.0.1:$WEB_PORT/accept-invitation}"
if [ -n "${CANDIDATE_REF:-}" ] && [ "${1:-}" = up ]; then
  mkdir -p "$STATE"; rm -rf "$STATE/candidate-src"; mkdir -p "$STATE/candidate-src"
  ( cd "$MAIN_ROOT" && git archive "$CANDIDATE_REF" ) | tar -x -C "$STATE/candidate-src" || { echo "routing_stack: cannot export $CANDIDATE_REF" >&2; exit 1; }
  git -C "$MAIN_ROOT" rev-parse "$CANDIDATE_REF" >"$STATE/candidate-src/.candidate-commit"
  ROOT="$STATE/candidate-src"
fi
die(){ echo "routing_stack: $*" >&2; exit 1; }
listener(){ ss -ltnp 2>/dev/null | grep ":$1 " | sed -E 's/.*pid=([0-9]+).*/\1/' | head -1; }

kcadm(){ docker exec -e KCPW="$KC_PW" "$KC_NAME" bash -c "/opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 --realm master --user admin --password \"\$KCPW\" >/dev/null 2>&1; /opt/keycloak/bin/kcadm.sh $*"; }

up(){
  command -v docker >/dev/null || die "docker required"
  mkdir -p "$STATE"; chmod 700 "$STATE"
  [ -f "$STATE/env" ] || printf 'KC_PW=%s\nSEED_PW=%s\nAUTH_SECRET=%s\nWS_KEY=%s\n' \
    "$(openssl rand -hex 12)" "Aa1!$(openssl rand -hex 10)" "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" >"$STATE/env"
  # the Keycloak admin client secret and the BFF attestation key (the joined ADMIN path needs both); added to an
  # env file written by an older run too
  grep -q '^ADMIN_SECRET=' "$STATE/env" || printf 'ADMIN_SECRET=%s\n' "$(openssl rand -hex 24)" >>"$STATE/env"
  mkdir -p "$STATE/approval-keys"; chmod 700 "$STATE/approval-keys"  # the approval OTP HMAC key (SBAM_APPROVAL_KEYS_DIR): 32 random bytes as 64 hex, 0600
  [ -f "$STATE/approval-keys/otp_hmac_key" ] || { openssl rand -hex 32 >"$STATE/approval-keys/otp_hmac_key"; chmod 600 "$STATE/approval-keys/otp_hmac_key"; }
  grep -q '^ATTEST_KEY=' "$STATE/env" || printf 'ATTEST_KEY=%s\n' "$(openssl rand -hex 32)" >>"$STATE/env"
  # shellcheck disable=SC1091
  . "$STATE/env"; KC_PW="$KC_PW"

  # --- PostgreSQL 16, TCP + scram (restricted logins authenticate by password) ---
  docker rm -f "$PG_NAME" >/dev/null 2>&1 || true
  docker run -d --name "$PG_NAME" --memory 1500m --cpus 3 -p "127.0.0.1:$PG_PORT:5432" \
    -e POSTGRES_USER=harness_owner -e POSTGRES_DB=labcontrol -e POSTGRES_PASSWORD="$PG_PW" \
    -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 -e POSTGRES_INITDB_ARGS="--auth-host=scram-sha-256" \
    "$PG_IMAGE" -c fsync=off -c synchronous_commit=off -c full_page_writes=off -c max_connections=200 >/dev/null
  for _ in $(seq 1 30); do docker exec "$PG_NAME" pg_isready -q -U harness_owner -d labcontrol && break; sleep 1; done
  docker exec "$PG_NAME" pg_isready -q -U harness_owner -d labcontrol || die "pg did not start"

  # --- central authority + RLS + per-tenant restricted principals + routing.json ---
  ( cd "$ROOT/server" && PYTHONPATH="$PWD/api:$PWD/contracts:$PWD/workers" \
      "$VENV" -I "$ROOT/scripts/e2e/provision_routing.py" --host 127.0.0.1 --port "$PG_PORT" \
      --password "$PG_PW" --db routing_ws --issuer "$ISSUER" --out "$STATE" --tenants "$TENANT_A,$TENANT_B" )

  # --- Keycloak 26.8 with the project realm + seed ---
  local kc="$ROOT/compose/keycloak"
  docker rm -f "$KC_NAME" >/dev/null 2>&1 || true
  docker run -d --name "$KC_NAME" --memory 1400m --cpus 2 -p "127.0.0.1:$KC_PORT:8080" \
    -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD="$KC_PW" \
    -e KC_HEALTH_ENABLED=true -e "KC_HOSTNAME=http://localhost:$KC_PORT" \
    -e KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true -e SEED_USER_PASSWORD="$SEED_PW" -e "WEB_PORT=$WEB_PORT" \
    -v "$kc/realm-bullm.json:/opt/keycloak/data/import/realm-bullm.json:ro" \
    -v "$kc/themes/bullm:/opt/keycloak/themes/bullm:ro" -v "$kc/seed.sh:/seed.sh:ro" \
    -v "$kc/password-blacklist.txt:/opt/keycloak/data/password-blacklists/common-passwords.txt:ro" \
    "$KC_IMAGE" start-dev --import-realm >/dev/null
  for _ in $(seq 1 90); do curl -fs "http://127.0.0.1:$KC_PORT/realms/bullm/.well-known/openid-configuration" >/dev/null 2>&1 && break; sleep 2; done
  curl -fs "http://127.0.0.1:$KC_PORT/realms/bullm/.well-known/openid-configuration" >/dev/null || die "keycloak realm not up"
  docker exec -e KC_URL=http://localhost:8080 -e KEYCLOAK_ADMIN_PASSWORD="$KC_PW" \
    -e SEED_USER_PASSWORD="$SEED_PW" -e "WEB_PORT=$WEB_PORT" -e "API_PORT=$API_PORT" \
    -e KEYCLOAK_ADMIN_CLIENT_SECRET="$ADMIN_SECRET" "$KC_NAME" bash /seed.sh >/dev/null

  # --- ACTIVATION GATE: the realm is HARDENED (DEC-MFA=all, ADR 0055: mandatory second factor for every session,
  # FDE included, and the realm emits `acr` from acr.loa.map). `seed.sh` leaves the stock dev realm; without this a
  # "routing-ready" stack would accept password-only sessions and mint no acr (same class as R-F1-004 / R-F2-001).
  # Applied here, then VERIFIED read-only; the stack is not routing-ready if --verify still finds a difference.
  # RT_SKIP_REALM_HARDEN=1 is an explicit opt-out for a scripted password-only login rehearsal: it says so loudly.
  if [ "${RT_SKIP_REALM_HARDEN:-0}" = 1 ]; then
    echo "WARNING: realm NOT hardened (RT_SKIP_REALM_HARDEN=1): this stack is NOT routing-ready (no MFA, no acr)" >&2
  else
    local harden=( "$VENV" -I "$ROOT/compose/keycloak/harden_realm.py" --url "http://127.0.0.1:$KC_PORT" \
      --mfa password --blacklist-mounted )  # no --origin: seed.sh already set the portal URIs for WEB_PORT (http)
    KEYCLOAK_ADMIN_PASSWORD="$KC_PW" "${harden[@]}" || die "harden_realm failed"
    KEYCLOAK_ADMIN_PASSWORD="$KC_PW" "${harden[@]}" --verify --allow-login-client sbam-swagger || die "realm not hardened: not routing-ready"
  fi

  # the swagger client: enable auth-code with PKCE + emit auth_time in the access token (session note)
  local sid; sid=$(kcadm "get clients -r bullm -q clientId=sbam-swagger --fields id --format csv --noquotes" | tr -d '\r')
  kcadm "get clients/$sid/protocol-mappers/models -r bullm --fields name --format csv --noquotes" 2>/dev/null | grep -qx auth_time || \
    kcadm "create clients/$sid/protocol-mappers/models -r bullm -b '{\"name\":\"auth_time\",\"protocol\":\"openid-connect\",\"protocolMapper\":\"oidc-usersessionmodel-note-mapper\",\"config\":{\"user.session.note\":\"AUTH_TIME\",\"claim.name\":\"auth_time\",\"jsonType.label\":\"long\",\"id.token.claim\":\"true\",\"access.token.claim\":\"true\"}}'" >/dev/null

  # --- BAM users (id MUST equal the Keycloak sub) ---
  : >"$STATE/ids.txt"
  for u in admin-a fde-a1 fde-a2 fde-ab admin-b fde-b1; do
    echo "$u $(kcadm "get users -r bullm -q username=$u -q exact=true --fields id --format csv --noquotes" | tr -d '\r')" >>"$STATE/ids.txt"
  done
  "$VENV" -I - "$STATE/ids.txt" "$PG_PORT" "$PG_PW" "$TENANT_A" "$TENANT_B" <<'PY'
import sys, psycopg
ids=dict(l.split() for l in open(sys.argv[1]) if len(l.split())==2)
port,pw,A,B=int(sys.argv[2]),sys.argv[3],sys.argv[4],sys.argv[5]
rows=[(A,'admin-a',['sbam-admin']),(A,'fde-a1',['sbam-fde']),(A,'fde-a2',['sbam-fde']),(A,'fde-ab',['sbam-fde']),(B,'admin-b',['sbam-admin']),(B,'fde-b1',['sbam-fde'])]
# NOTE: fde-ab's TENANT-B row is not seeded: users.id is the PK and must equal the sub, so a second
# tenant row needs a non-sub id (design gap; multi-tenant membership needs the workspace directory).
with psycopg.connect(host='127.0.0.1',port=port,user='harness_owner',password=pw,dbname='routing_ws',autocommit=True) as c:
    c.execute("DELETE FROM sbam.users")
    for t,u,roles in rows:
        c.execute("INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) VALUES(%s,%s,%s,%s,%s,'ACTIVE',1)",(ids[u],t,ids[u],f"{u}@sbam.test",roles))
PY

  # --- provisioning prerequisites for the invitation leg: each tenant row names its Keycloak organization (the provisioner
  # refuses a tenant without one), and the realm can send the account-setup mail through a sink when RT_REALM_SMTP_HOST is set.
  for t in "$TENANT_A" "$TENANT_B"; do
    oid=$(kcadm "get organizations -r bullm -q max=1000 --fields id,alias --format csv --noquotes" | tr -d '\r' | grep ",$t\$" | cut -d, -f1 || true)
    [ -n "$oid" ] && docker exec "$PG_NAME" psql -q -U harness_owner -d routing_ws -c "UPDATE sbam.tenants SET keycloak_org_id='$oid' WHERE id='$t'" >/dev/null || true
  done
  if [ -n "${RT_REALM_SMTP_HOST:-}" ]; then
    kcadm "update realms/bullm -s 'smtpServer={\"host\":\"$RT_REALM_SMTP_HOST\",\"port\":\"${RT_REALM_SMTP_PORT:-1025}\",\"from\":\"noreply@sbam.test\"}'" >/dev/null || true
  fi

  # --- routing-ready activation (R-F1-004): the schema OWNER strips the legacy runtime role's access ---
  ( cd "$ROOT/server" && SBAM_OWNER_DSN="postgresql+psycopg://harness_owner:$PG_PW@127.0.0.1:$PG_PORT/routing_ws" \
    PYTHONPATH="$PWD/api:$PWD/contracts:$PWD/workers" "$VENV" -I -m sbam_api.tenancy.activate_routing ) \
    || die "activate_routing failed"

  # --- joined ADMIN/FDE commands (JOINED_COMMANDS=required): the deployment controller's recovery lease, published
  # OUTSIDE SQL (owner-writable only, never group/world writable). A rehearsal publishes a long-lived one; the fence
  # still caps every permit at 30 s. RT_JOINED=0 is an explicit opt-out (legacy request path) for a quick smoke.
  JOINED="${RT_JOINED:-1}"; if [ "$JOINED" = 1 ]; then JOINED=required; else JOINED=off; fi
  "$VENV" -I - "$STATE/recovery-lease.json" <<'PY'
import json, os, sys
from datetime import UTC, datetime, timedelta
path = sys.argv[1]
# generation/deployment_id must match the runtime stamp (joined_runtime.deployment_id="local");
# a mismatch denies every joined mutation with recovery_changed.
body = {"deployment_id": "local", "generation": 1, "valid_until": (datetime.now(UTC) + timedelta(days=30)).isoformat()}
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as handle:
    json.dump(body, handle)
os.chmod(path, 0o600)
PY

  # --- BAM API: DB_ROUTING=on, SESSION_ENFORCEMENT=on, the workspace/operator/invitation LOGINs configured ---
  [ -n "$(listener "$API_PORT")" ] && kill "$(listener "$API_PORT")" 2>/dev/null || true
  mkdir -p "$STATE/storage"
  ( cd "$ROOT/server" && DATABASE_URL="postgresql+psycopg://harness_owner:$PG_PW@127.0.0.1:$PG_PORT/routing_ws" \
    DB_ROUTING=on DB_ROUTING_CONFIG="$STATE/routing.json" \
    KEYCLOAK_ISSUER="$ISSUER" KEYCLOAK_AUDIENCE=sbam-api \
    SESSION_ENFORCEMENT=on SBAM_ENV=development STORAGE_ROOT="$STATE/storage" \
    REQUIRE_ADMIN_APPROVAL="${REQUIRE_ADMIN_APPROVAL:-on}" \
    TEMPORAL_HOST=127.0.0.1:1 WORKSPACE_CONTEXT_KEY="$WS_KEY" \
    KEYCLOAK_ADMIN_CLIENT_SECRET="$ADMIN_SECRET" BFF_ATTESTATION_KEY="$ATTEST_KEY" \
    JOINED_COMMANDS="$JOINED" RECOVERY_LEASE_PATH="$STATE/recovery-lease.json" \
    WORKSPACE_CONFIG="$STATE/workspace.json" OPERATOR_CONFIG="$STATE/operator.json" \
    INVITATION_ACCEPT_CONFIG="$STATE/invitation-accept.json" \
    SBAM_INVITATION_ACCEPT_URL="$ACCEPT_URL" SBAM_APPROVAL_KEYS_DIR="$STATE/approval-keys" SBAM_APPROVAL_KEY_VERSION=1 \
    SBAM_SMTP_HOST=127.0.0.1 SBAM_SMTP_PORT="$SMTP_SINK_PORT" SBAM_SMTP_FROM=noreply@sbam.test SBAM_SMTP_SECURITY=none SBAM_SMTP_RELAY=true \
    PYTHONPATH="$PWD/api:$PWD/contracts:$PWD/workers" \
    setsid nohup "$VENV" -m uvicorn sbam_api.main:create_app --factory \
      --host 127.0.0.1 --port "$API_PORT" >"$STATE/api.log" 2>&1 </dev/null & disown )
  # /me needs auth; any HTTP response (incl. 401) means the API is serving.
  for _ in $(seq 1 60); do [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$API_PORT/api/v1/me")" != 000 ] && break; sleep 1; done
  if [ "${RT_SKIP_REALM_HARDEN:-0}" != 1 ]; then  # first sign-in enrols TOTP (kc_authcode.py), admins included
    for u in admin-a admin-b fde-a1; do token "$u" >/dev/null || die "could not enrol TOTP for $u"; done
  fi
  [ -f "$ROOT/.candidate-commit" ] && echo "candidate commit: $(cat "$ROOT/.candidate-commit")  invitation link base: $ACCEPT_URL"
  echo "NOTE: up regenerates secrets; a web (BFF) server started earlier keeps the OLD BFF_ATTESTATION_KEY and every joined write will 401 until restarted with ATTEST_KEY from $STATE/env"
  echo "routing stack up: api :$API_PORT (DB_ROUTING=on)  keycloak :$KC_PORT  pg :$PG_PORT  ($STATE)"
}

token(){
  local user="${1:?usage: token USER}"
  # shellcheck disable=SC1091
  . "$STATE/env"
  "$VENV" -I "$ROOT/scripts/e2e/kc_authcode.py" --kc "http://localhost:$KC_PORT" --user "$user" --password "$SEED_PW" --totp-dir "$STATE/otp-authcode"
}

down(){
  [ -n "$(listener "$API_PORT")" ] && kill "$(listener "$API_PORT")" 2>/dev/null || true
  docker rm -f "$KC_NAME" "$PG_NAME" >/dev/null 2>&1 || true
  rm -rf "$STATE"
  echo "routing stack down"
}

case "${1:-}" in
  up) up ;;
  token) shift; token "$@" ;;
  down) down ;;
  *) echo "usage: $0 up|token USER|down" >&2; exit 2 ;;
esac
