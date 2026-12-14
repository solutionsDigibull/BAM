# Keycloak admin service account `sbam-api-admin` (#795 item 9)

`sbam-api-admin` is the confidential client whose service account lets SBAM manage Keycloak: tenant
organizations, tenant users, and reading Keycloak events into the audit log. It is the most powerful
credential SBAM holds after the Keycloak admin password, so this page covers what it may do, where
it may be used from, how to rotate its secret and how its use is watched.

How it is created: `keycloak-seed` on laptops and CI (`compose/keycloak/seed.sh`,
`ensure_api_admin_client`), once by hand in deployed realms (`prerequisites.md`, "Keycloak service
account for tenants"). The realm file never holds it, because the realm file holds no secrets.

## Least privilege: what it holds, and what SBAM uses

Every call is in `server/api/sbam_api/identity/keycloak_admin.py` (API) or
`server/api/sbam_api/identity/keycloak_events.py` (the `ImportKeycloakEvents` schedule on the ingest
worker). Both use the admin REST API of the `bullm` realm only.

| Admin REST call | Used for | Needs (`realm-management` role) |
|---|---|---|
| `POST/DELETE organizations`, `POST organizations/{id}/members`, `GET organizations` | tenant create, its compensating delete, invite into the tenant | `manage-realm` (Keycloak 26.8 refuses the organizations API with `manage-users`) |
| `POST users`, `PUT users/{id}` (enabled), `DELETE users/{id}` | invite, deactivate or reactivate, invite rollback | `manage-users` |
| `PUT users/{id}/execute-actions-email` | the invite email (set password, verify email) | `manage-users` |
| `POST users/{id}/logout` | end a user's sessions (deactivation, role change, tenant suspension #795) | `manage-users` |
| `POST/DELETE users/{id}/role-mappings/realm`, `GET roles/{name}` | portal roles | `manage-users` (mapping), `view-realm` (role read, part of `manage-realm`) |
| `GET events`, `GET admin-events` | Keycloak events into `audit_log` (A-18b) | `view-events` (not part of `manage-realm`) |

What it is granted (seed.sh): `manage-realm`, `manage-users`, `view-users`, `query-users`,
`view-events`.

Recommendations:
- **Keep** `manage-realm`, `manage-users` and `view-events`: each is needed by a call above.
- **Remove `view-users` and `query-users`.** SBAM never lists or searches users (no `GET users`,
  no `GET users?search=`), and Keycloak treats `manage-users` as able to view users. They add
  nothing SBAM uses. Not removed in code yet: it is not proven against a live Keycloak, and the
  integration helpers (`server/tests/integration/test_identity.py keycloak_admin`) look users up as
  this account. To remove them in a realm, first run the identity integration tests with the roles
  removed (Clients, sbam-api-admin, Service account roles, unassign `view-users` and `query-users`),
  then drop both from `ensure_api_admin_client` in seed.sh in the same PR.
- **`manage-realm` is the broad one** (realm settings, clients, flows). It is only there because the
  organizations API demands it. Re-check on every Keycloak upgrade whether a narrower role
  (`manage-organizations`, if Keycloak adds one) is enough, and switch.

## Network containment

- The account is used from two containers only: `sbam-api` and `worker-ingest`
  (`compose/compose.deploy.yaml`, Docker secret `keycloak_admin_client_secret`, `root:sbam-secrets` mode 0440).
  No other service mounts the secret.
- They reach Keycloak on the internal network (`KEYCLOAK_INTERNAL_URL`, http://keycloak:8080/realms/bullm), not through the public
  proxy. The proxy answers 404 for the admin REST paths on the public hostname (`KC_HOSTNAME`), and
  the admin console and admin REST links point at the Netbird address (`KC_HOSTNAME_ADMIN`,
  `SBAM_OPS_BIND`), so the secret is useless from the internet even if it leaks.
- Keycloak's admin port is published on the Netbird address only (`ports` in compose.deploy.yaml);
  `compose/netbird/policies.json` decides who on the mesh reaches it.

## Rotating the secret

Rotate on a schedule (every 90 days), when someone with access leaves, and at once on any suspected
leak. On the VM, in the release directory, as the deploy user:

```bash
compose="docker compose -f compose/compose.yaml -f compose/compose.deploy.yaml"
kc="$compose exec -T keycloak /opt/keycloak/bin/kcadm.sh"
# 1. Sign kcadm in as the Keycloak admin (the password stays in the container's secret file)
$compose exec -T keycloak sh -c '/opt/keycloak/bin/kcadm.sh config credentials \
  --server http://localhost:8080 --realm master --user admin \
  --password "$(cat /run/secrets/keycloak_admin_password)"'
# 2. A new secret, written straight to the Docker secret file (never echoed)
secrets="${SBAM_SECRETS_DIR:-/etc/sbam/secrets}"
umask 077 && openssl rand -hex 32 | tr -d '\n' > "$secrets/keycloak_admin_client_secret.new"
# 3. Set it on the client in Keycloak
cid=$($kc get clients -r bullm -q clientId=sbam-api-admin --fields id --format csv --noquotes)
$kc update "clients/$cid" -r bullm -s "secret=$(cat "$secrets/keycloak_admin_client_secret.new")"
# 4. Swap the file and restart the two services that use it
mv "$secrets/keycloak_admin_client_secret.new" "$secrets/keycloak_admin_client_secret"
chgrp sbam-secrets "$secrets/keycloak_admin_client_secret" && chmod 0440 "$secrets/keycloak_admin_client_secret"
$compose up -d --force-recreate sbam-api worker-ingest
```

Between steps 3 and 4 the running services still hold the old secret: Keycloak admin calls answer
503 `IDP_UNAVAILABLE` (tenant creation, invites, role changes) and user changes stay pending until
the relay converges them (A-13). Keep the gap short. Check afterwards:

- `python -m sbam_api.identity.tenant_cli create --name <throwaway> --operator <you>` prints `created <id>` (then suspend it), or
- the next `ImportKeycloakEvents` run in Temporal succeeds (every 5 minutes).

Laptops: change `KEYCLOAK_ADMIN_CLIENT_SECRET` in `compose/.env` and re-run `keycloak-seed` (it sets
the client secret from the variable each run), then restart `sbam-api` and `worker-ingest`.

## Watching its use

Every admin change the account makes reaches the audit log as `KEYCLOAK_ADMIN_<OPERATION>_<RESOURCE>`
with the account's user id as the actor (A-18b, `ImportKeycloakEvents`). Alerting on those rows
(admin changes outside SBAM's own flows, realm or client changes, a burst of user deletes) is #1038,
together with the `LOGIN_ERROR` and `invalid_redirect_uri` alerts. Until #1038 lands, review
`GET /admin/audit?entity_type=keycloak_admin_event` after any incident.
