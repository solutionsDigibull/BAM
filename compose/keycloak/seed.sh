#!/bin/bash
# Local/dev seed for realm `bullm` (#47, E2.1): two tenants and their users. Runs as the one-off
# `keycloak-seed` job from compose.override.yaml, never in staging/prod (the realm file has no users).
# Re-runnable: everything is created only if missing; passwords are reset to SEED_USER_PASSWORD.
#
# Tenants are Keycloak Organizations whose alias IS the tenant UUID, so the token carries
# "tenant_id": ["<uuid>"] (ADR 0002, amended). The UUIDs are fixed so tests and fixtures can use them.
set -euo pipefail

kc="${KCADM:-/opt/keycloak/bin/kcadm.sh}" # KCADM: a test double (server/tests/unit/test_828_keycloak_seed_skip.py)
realm=bullm
TENANT_A=6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11
TENANT_B=8d2b9c4e-5f60-4a18-b3c7-2e9d4f1a6c22

"$kc" config credentials --server "${KC_URL:-http://keycloak:8080}" --realm master \
  --user admin --password "$KEYCLOAK_ADMIN_PASSWORD" >/dev/null

# Skip the whole seed when it already ran with this script and these inputs (#828). The seed makes about 60 kcadm
# calls (a JVM each) and used to take 3 to 8 minutes on every `up`. The fingerprint is kept in the realm attribute
# sbamSeedFingerprint; a changed script or input, or a fresh realm, runs the full seed. SEED_FORCE=1 forces it (for
# example after a user was changed by hand). Dev only: staging and prod never run this script.
# Read the whole realm: `--fields attributes` lists no custom attributes (it shows an empty map).
fingerprint=$({ cat "$0"; printf '%s\n%s\n%s\n%s\n' "$SEED_USER_PASSWORD" "${KEYCLOAK_ADMIN_CLIENT_SECRET:-}" \
  "${API_PORT:-8000}" "${WEB_PORT:-3000}"; } | sha256sum | cut -d' ' -f1)
if [ -z "${SEED_FORCE:-}" ] && "$kc" get "realms/$realm" 2>/dev/null \
  | grep -q "\"sbamSeedFingerprint\" *: *\"$fingerprint\""; then
  echo "seed up to date (set SEED_FORCE=1 to run it anyway)"
  exit 0
fi

csv() { "$kc" get "$@" -r "$realm" --format csv --noquotes; }

org_id() { # alias. `search` matches name/domain, not alias, so filter here (the image has no awk).
  csv organizations -q max=1000 --fields id,alias | grep ",$1\$" | cut -d, -f1 || true
}

ensure_org() { # alias name domain
  if [ -z "$(org_id "$1")" ]; then
    "$kc" create organizations -r "$realm" -s alias="$1" -s name="$2" \
      -s "domains=[{\"name\": \"$3\"}]" >/dev/null
    echo "created org $2 ($1)"
  fi
}

user_id() { # username
  csv users -q username="$1" -q exact=true --fields id
}

ensure_user() { # username role [org alias...]
  local username=$1 role=$2
  shift 2
  if [ -z "$(user_id "$username")" ]; then
    "$kc" create users -r "$realm" -s username="$username" -s email="$username@sbam.test" \
      -s emailVerified=true -s enabled=true -s firstName="$username" -s lastName=Seed >/dev/null
    echo "created user $username"
  fi
  "$kc" set-password -r "$realm" --username "$username" --new-password "$SEED_USER_PASSWORD"
  "$kc" add-roles -r "$realm" --uusername "$username" --rolename "$role"
  local uid
  uid=$(user_id "$username")
  for alias in "$@"; do
    local oid
    oid=$(org_id "$alias")
    if ! csv "organizations/$oid/members" --fields username | grep -qx "$username"; then
      "$kc" create "organizations/$oid/members" -r "$realm" -b "\"$uid\"" >/dev/null
      echo "added $username to $alias"
    fi
  done
}

ensure_email_verified_mapper() { # AUTH: `--import-realm` only imports a realm that does not already
  # exist (see the header above and compose.yaml), so a realm created before the `email` scope's
  # `email verified` mapper landed never receives it on a plain restart: every access token for that
  # realm keeps missing `email_verified`, and invitations/service.py's accept_membership
  # (`ok = bool(email) and account.email_verified`) then always takes the ok=False branch and 404s,
  # for every account, no matter how correct the token/tenant/email actually are. Found only against
  # a REAL Keycloak with an existing realm; no unit test with a fake IdP can see it. Idempotent: adds
  # the mapper only if missing, and only (re)binds `email` to the portal clients if a client somehow
  # lost it.
  local scope_id
  scope_id=$(csv client-scopes --fields id,name | grep ",email\$" | cut -d, -f1 || true)
  if [ -z "$scope_id" ]; then
    echo "WARNING: client scope 'email' not found; skipping email_verified mapper reconciliation" >&2
    return
  fi
  if ! csv "client-scopes/$scope_id/protocol-mappers/models" --fields name | grep -qx "email verified"; then
    "$kc" create "client-scopes/$scope_id/protocol-mappers/models" -r "$realm" -f - >/dev/null <<'JSON'
{
  "name": "email verified",
  "protocol": "openid-connect",
  "protocolMapper": "oidc-usermodel-property-mapper",
  "config": {
    "user.attribute": "emailVerified",
    "claim.name": "email_verified",
    "jsonType.label": "boolean",
    "access.token.claim": "true",
    "id.token.claim": "true",
    "introspection.token.claim": "true"
  }
}
JSON
    echo "added the email verified mapper to the email client scope (realm existed before it did)"
  fi
  local portal cid
  for portal in admin fde; do
    cid=$(csv clients -q clientId="sbam-$portal" --fields id)
    if [ -n "$cid" ] \
      && ! csv "clients/$cid/default-client-scopes" --fields name | grep -qx email; then
      "$kc" update "clients/$cid/default-client-scopes/$scope_id" -r "$realm" -n >/dev/null
      echo "bound email (email_verified) as a default scope of sbam-$portal"
    fi
  done
}

ensure_auth_time_mapper() { # AUTH-01/HOST-01: `--import-realm` only imports a realm that does not
  # already exist (see the header above and compose.yaml), so a realm created before the `basic`
  # scope's `auth_time` mapper landed (a9906da0) never receives it on a plain restart: every access
  # token for that realm keeps missing `auth_time`, and the privileged workspace-select freshness
  # gate (workspace_router._require_recent_authentication) then fails closed for every admin, every
  # time, no matter how recently they signed in. Found only against a REAL Keycloak with an existing
  # realm; no unit test with a fake IdP can see it. Idempotent: adds the mapper only if missing, and
  # only (re)binds `basic` to the portal clients if a client somehow lost it.
  local scope_id
  scope_id=$(csv client-scopes --fields id,name | grep ",basic\$" | cut -d, -f1 || true)
  if [ -z "$scope_id" ]; then
    echo "WARNING: client scope 'basic' not found; skipping auth_time mapper reconciliation" >&2
    return
  fi
  if ! csv "client-scopes/$scope_id/protocol-mappers/models" --fields name | grep -qx auth_time; then
    "$kc" create "client-scopes/$scope_id/protocol-mappers/models" -r "$realm" -f - >/dev/null <<'JSON'
{
  "name": "auth_time",
  "protocol": "openid-connect",
  "protocolMapper": "oidc-usersessionmodel-note-mapper",
  "config": {
    "user.session.note": "AUTH_TIME",
    "claim.name": "auth_time",
    "jsonType.label": "long",
    "access.token.claim": "true",
    "id.token.claim": "true",
    "introspection.token.claim": "true"
  }
}
JSON
    echo "added the auth_time mapper to the basic client scope (realm existed before it did)"
  fi
  local portal cid
  for portal in admin fde; do
    cid=$(csv clients -q clientId="sbam-$portal" --fields id)
    if [ -n "$cid" ] \
      && ! csv "clients/$cid/default-client-scopes" --fields name | grep -qx basic; then
      "$kc" update "clients/$cid/default-client-scopes/$scope_id" -r "$realm" -n >/dev/null
      echo "bound basic (auth_time) as a default scope of sbam-$portal"
    fi
  done
}

ensure_api_admin_client() { # sbam-api's service account for tenant organizations (#49)
  if [ -z "${KEYCLOAK_ADMIN_CLIENT_SECRET:-}" ]; then
    echo "KEYCLOAK_ADMIN_CLIENT_SECRET unset: skipping sbam-api-admin (tenant creation answers 503)"
    return
  fi
  local cid
  cid=$(csv clients -q clientId=sbam-api-admin --fields id)
  if [ -z "$cid" ]; then
    cid=$("$kc" create clients -r "$realm" -s clientId=sbam-api-admin -s publicClient=false \
      -s serviceAccountsEnabled=true -s standardFlowEnabled=false -s directAccessGrantsEnabled=false -i)
    echo "created client sbam-api-admin"
  fi
  "$kc" update "clients/$cid" -r "$realm" -s "secret=$KEYCLOAK_ADMIN_CLIENT_SECRET"
  # The organizations admin API needs manage-realm (manage-users is refused, Keycloak 26.8).
  "$kc" add-roles -r "$realm" --uusername service-account-sbam-api-admin \
    --cclientid realm-management --rolename manage-realm
  # Inviting and editing tenant users (#50).
  "$kc" add-roles -r "$realm" --uusername service-account-sbam-api-admin \
    --cclientid realm-management --rolename manage-users --rolename view-users \
    --rolename query-users
  # Reading login errors and admin changes into the audit log (A-18b).
  "$kc" add-roles -r "$realm" --uusername service-account-sbam-api-admin \
    --cclientid realm-management --rolename view-events
}

ensure_swagger_client() { # the local API docs' Authorize button (#656): PKCE, like the web clients
  local origin="http://localhost:${API_PORT:-8000}" cid
  cid=$(csv clients -q clientId=sbam-swagger --fields id)
  if [ -z "$cid" ]; then
    "$kc" create clients -r "$realm" -f - >/dev/null <<JSON
{
  "clientId": "sbam-swagger",
  "name": "SBAM API docs (dev only)",
  "publicClient": true,
  "standardFlowEnabled": true,
  "directAccessGrantsEnabled": false,
  "implicitFlowEnabled": false,
  "serviceAccountsEnabled": false,
  "redirectUris": ["$origin/api/v1/docs/oauth2-redirect"],
  "webOrigins": ["$origin"],
  "attributes": {"pkce.code.challenge.method": "S256"},
  "defaultClientScopes": ["basic", "profile", "email", "roles", "organization"],
  "protocolMappers": [{
    "name": "sbam-api audience",
    "protocol": "openid-connect",
    "protocolMapper": "oidc-audience-mapper",
    "config": {"included.custom.audience": "sbam-api", "access.token.claim": "true", "id.token.claim": "false"}
  }]
}
JSON
    echo "created client sbam-swagger"
  else # re-run: follow a changed API_PORT
    "$kc" update "clients/$cid" -r "$realm" -s "redirectUris=[\"$origin/api/v1/docs/oauth2-redirect\"]"       -s "webOrigins=[\"$origin\"]"
  fi
}

ensure_web_clients() { # the portals' sign-in URIs follow WEB_PORT (#795); the realm file sets them on first import only
  local origin="http://localhost:${WEB_PORT:-3000}" portal cid
  for portal in admin fde; do # the same URIs as realm-bullm.json (test_795_keycloak_clients.py checks)
    cid=$(csv clients -q clientId="sbam-$portal" --fields id)
    if [ -n "$cid" ]; then
      "$kc" update "clients/$cid" -r "$realm" \
        -s "redirectUris=[\"$origin/api/auth/callback/keycloak-$portal\"]" -s "webOrigins=[\"$origin\"]" \
        -s "attributes.\"post.logout.redirect.uris\"=$origin/login-$portal"
    fi
  done
}

ensure_smtp() { # No mail catcher in dev (ADR 0048): Keycloak's own mail stays off and so does self-service reset.
  # BAM sends invitations itself (email_outbox); deployed realms get the mail server from harden_realm.py.
  "$kc" update "realms/$realm" -s 'smtpServer={}' -s resetPasswordAllowed=false # {} also clears a Mailpit left by an older seed
  echo "keycloak mail: off (dev has no mail server; deployed realms: harden_realm.py)"
}

# Local sign-in (#719, DIG-8): the BuLLM login theme, and Keycloak's "Organization Identity-First Login" step, the
# same as the deployed flow (browser-mfa, see render_realm.py). It is the only step that asks a member of two
# organisations (e.g. fde-ab) which tenant to work in; without it their token carries no tenant and every tenant route
# answers 404. Keycloak runs it only for a client that asks for `organization` (the FDE portal: username page, then
# password page); the admin portal keeps one form. Re-runnable: both steps set a value (a realm
# seeded before DIG-8 had the step switched off; this turns it back on).
use_login_theme() {
  "$kc" update "realms/$realm" -s loginTheme=bullm >/dev/null
  echo "login theme: bullm"
}
use_account_theme() {
  "$kc" update "realms/$realm" -s accountTheme=bullm >/dev/null
  echo "account theme: bullm"
}
identity_first_login() {
  local step
  step=$(csv authentication/flows/browser/executions --fields id,displayName,level | grep ',Organization,0$' | cut -d, -f1 || true)
  if [ -n "$step" ]; then
    "$kc" update authentication/flows/browser/executions -r "$realm" -b "{\"id\":\"$step\",\"requirement\":\"ALTERNATIVE\"}" >/dev/null
    echo "browser flow: identity-first step on (organisation picker)"
  fi
}
use_login_theme
use_account_theme
identity_first_login
ensure_email_verified_mapper
ensure_auth_time_mapper
ensure_api_admin_client
ensure_swagger_client
ensure_web_clients
ensure_smtp
ensure_org "$TENANT_A" "Tenant A" tenant-a.test
ensure_org "$TENANT_B" "Tenant B" tenant-b.test

ensure_user super-admin super-admin # no organization: no tenant_id claim
ensure_user admin-a sbam-admin "$TENANT_A"
ensure_user fde-a1 sbam-fde "$TENANT_A"
ensure_user fde-a2 sbam-fde "$TENANT_A"
ensure_user admin-b sbam-admin "$TENANT_B"
ensure_user fde-b1 sbam-fde "$TENANT_B"
ensure_user fde-ab sbam-fde "$TENANT_A" "$TENANT_B" # two orgs: claim absent unless one is selected
"$kc" update "realms/$realm" -s "attributes.sbamSeedFingerprint=$fingerprint" >/dev/null
echo "seed complete"
