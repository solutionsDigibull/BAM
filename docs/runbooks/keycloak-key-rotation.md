# Keycloak: rotating the realm's signing keys and the client secret (#795 item 17)

The `bullm` realm signs every token with an RSA key (`rsa-generated`) and signs or encrypts its own
internal tokens with `hmac-generated-hs512` and `aes-generated` (email action links, the
reset-credentials flow). Keycloak created these providers when the realm was imported; nothing in
the repo pins their key material. The only confidential client is `sbam-api-admin` (the portal
clients and `sbam-swagger` are public PKCE clients with no secret).

Rotate the signing key once a year, and at once if the database or a backup copy leaked (the private
keys live in the `keycloak` database). Rotate the client secret as in
[keycloak-admin-service-account.md](keycloak-admin-service-account.md).

## Before you start

Run on the VM, in the release directory, as the deploy user. kcadm signs in with the admin password
read inside the container from its secret file, so it never reaches your shell or history:

```bash
compose="docker compose -f compose/compose.yaml -f compose/compose.deploy.yaml"
kc="$compose exec -T keycloak /opt/keycloak/bin/kcadm.sh"
$compose exec -T keycloak sh -c '/opt/keycloak/bin/kcadm.sh config credentials \
  --server http://localhost:8080 --realm master --user admin \
  --password "$(cat /run/secrets/keycloak_admin_password)" >/dev/null'
# The current keys: provider id, algorithm, status (ACTIVE signs, PASSIVE only verifies), priority
$kc get keys -r bullm --fields 'keys(providerId,algorithm,status,providerPriority,kid)'
realm_id=$($kc get realms/bullm --fields id --format csv --noquotes)
```

## Rotate the RSA signing key (no downtime)

Keycloak signs with the ACTIVE key of the highest priority and verifies with every ACTIVE or PASSIVE
key. The API fetches Keycloak's JWKS and, on a token whose `kid` it does not know, fetches it again
(at most every 30 s, `core/auth.py` `Jwks`), so a new key needs no restart of sbam-api.

1. Add the new key with a higher priority than the current one (the default provider has 100):

   ```bash
   name="rsa-$(date -u +%Y%m%d)"
   $kc create components -r bullm -s name="$name" -s providerId=rsa-generated \
     -s providerType=org.keycloak.keys.KeyProvider -s parentId="$realm_id" \
     -s 'config.priority=["200"]' -s 'config.enabled=["true"]' -s 'config.active=["true"]' \
     -s 'config.keySize=["2048"]' -s 'config.algorithm=["RS256"]'
   ```

   New tokens are signed with it from now on. Tokens signed with the old key still verify.
2. Check: `$kc get keys -r bullm --fields 'keys(providerId,status,providerPriority,kid)'` lists the
   new key first; a fresh sign-in to the FDE portal works and an API call answers 200.
3. Make the old key PASSIVE (it verifies, it no longer signs). Its component id:

   ```bash
   $kc get components -r bullm -q type=org.keycloak.keys.KeyProvider --fields id,name,providerId
   $kc update components/<old id> -r bullm -s 'config.active=["false"]'
   ```

4. Wait until nothing signed with the old key can still be in use: the SSO max lifespan,
   **10 hours** (`ssoSessionMaxLifespan`; access tokens last 300 s, and the portal clients have no
   offline tokens). Then delete the old provider:

   ```bash
   $kc delete components/<old id> -r bullm
   ```

   After a suspected leak, skip the wait: delete the old key at once and accept that every user signs
   in again.

## Rotate the HMAC and AES keys

Same steps with `-s providerId=hmac-generated-hs512` (add `-s 'config.secretSize=["64"]'` and
`-s 'config.algorithm=["HS512"]'`, drop the RSA-only settings) and `-s providerId=aes-generated`
(`-s 'config.secretSize=["16"]'`). Deleting an old HMAC key invalidates outstanding email links
(invites and password resets): users ask for a new one. Rotate it outside business hours.

## Roll back

Within the same day, before step 4: set the old key ACTIVE again
(`-s 'config.active=["true"]'`) and delete or disable the new one
(`-s 'config.enabled=["false"]'`). After the old key is deleted there is no way back: issue new
sessions, which is what a sign-in does.

## Record it

Note the date, the old and new `kid`s (never key material) and who rotated, in the ops log or the
release PR. Keycloak's admin events record the change (`KEYCLOAK_ADMIN_CREATE_COMPONENT` and
`KEYCLOAK_ADMIN_UPDATE_COMPONENT` in the audit log); alerting on unexpected component changes is #1038.
