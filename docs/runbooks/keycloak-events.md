# Keycloak event alerts (#1038)

Three operator alerts watch Keycloak's own events: failed sign-ins, refused redirect URIs and configuration changes.
The worker's `ImportKeycloakEvents` schedule reads the events every 5 minutes, writes them to `audit_log`
(`entity_type` `keycloak_event` or `keycloak_admin_event`, #541) and counts each new one in
`sbam_keycloak_events_total{type, client, error}` or `sbam_keycloak_admin_events_total{operation, resource, client}`.
It counts before the audit log's cap of 5 failed sign-ins per user or address per run, so a burst of 300 counts 300.

**Latency:** an event reaches Prometheus up to about 5.5 minutes after it happened (the 5-minute schedule plus the
30 s metric export), then the rule needs its `for` of 1 minute. Expect an alert 2 to 7 minutes after the event.
Each alert resolves by itself 5 minutes after the last event.

**No tenant in the alert:** the metrics carry no user, tenant or address. Find them in the audit log. On the VM:

```bash
compose="docker compose -f compose/compose.yaml -f compose/compose.deploy.yaml"
sql() { $compose exec -T postgres psql -U postgres -d sbam -c "$1"; }
```

If the schedule itself is failing, these alerts stay quiet: check the `import-keycloak-events` schedule in the Temporal
UI. A run fails with `KeycloakEventsUnreadable` when the `sbam-api-admin` service account lost `view-events`.

## Failed sign-ins

`sbam-keycloak-login-errors`: more than 20 `LOGIN_ERROR` events in 5 minutes on one client.

1. See who and from where, newest first. The usernames people typed are never copied; `ip` is the /24 or /48:

   ```bash
   sql "select at, tenant_id, actor_id, after->>'error' as error, after->>'ip' as ip
        from sbam.audit_log where entity_type = 'keycloak_event' and action = 'KEYCLOAK_LOGIN_FAILED'
        and at > now() - interval '30 minutes' order by at desc limit 50"
   ```

   A `KEYCLOAK_EVENTS_SUPPRESSED` row means the cap folded a burst: `after->>'suppressed'` is how many.
2. Read the `error`:
   - `invalid_user_credentials` from one address against many users: password spraying. Brute-force detection
     locks the accounts temporarily. Block the network at the proxy if it keeps on.
   - `invalid_user_credentials` against one user: that user, or someone guessing their password. Ask the tenant
     admin.
   - `user_disabled` or `user_temporarily_disabled`: a locked or suspended account still trying.
   - `client_not_found` (client `unknown`): someone calling Keycloak with made-up client ids. That's a probe and
     not a breakage.
   - Anything else on one client right after a deploy: the client is misconfigured. Check the deploy log.
3. If it's an attack on one tenant, tell that tenant's admin, and record the incident in the ops log.

## Invalid redirect URI

`sbam-keycloak-invalid-redirect`: a sign-in asked for a `redirect_uri` the client does not allow.

1. Right after a deploy or a change of `WEB_URL` / `ADMIN_URL`: the portal's URL and the client's `redirectUris`
   disagree. Every sign-in on that portal fails. Compare them, then re-render the realm (`render_realm.py`) or
   fix the env, and redeploy.
2. Otherwise someone is trying to send sign-in codes to a URL they control (open-redirect probing). Keycloak
   refused it, so no code left. Find the source:

   ```bash
   sql "select at, after->>'client' as client, after->>'ip' as ip from sbam.audit_log
        where entity_type = 'keycloak_event' and after->>'error' = 'invalid_redirect_uri'
        and at > now() - interval '1 hour' order by at desc"
   ```

   Keycloak does not record the URI asked for. Block the network at the proxy if it keeps on.

## Configuration changed

`sbam-keycloak-config-changed`: an admin event changed the realm, a client, a client scope or mapper, a role
definition, an authentication flow, a required action, an identity provider or a key provider (`COMPONENT`). It also
fires when a role was granted or removed by anything other than SBAM's own `sbam-api-admin` service account (the
console, `admin-cli`). SBAM's own grants are in the audit log as SBAM actions.

1. **Right after a deploy this is expected:** `seed.sh` and `harden_realm.py` change the realm through `admin-cli`.
   Check that the alert started within minutes of the deploy, and you're done.
2. Otherwise find who did it and what changed:

   ```bash
   sql "select at, actor_id, action, after->>'path' as path, after->>'roles' as roles, after->>'ip' as ip
        from sbam.audit_log where entity_type = 'keycloak_admin_event'
        and at > now() - interval '1 hour' order by at desc"
   ```

   `actor_id` is the Keycloak user id of the admin who did it. Look it up in the master realm (`kcadm get users/<id>
   -r master`) or in `bullm`.
3. An unknown actor, or the client `sbam-api-admin` changing anything but users, organizations and role mappings:
   treat it as a compromised credential. Rotate the admin password, the `sbam-api-admin` secret
   (`keycloak-admin-service-account.md`) and the signing keys (`keycloak-key-rotation.md`). Then undo the change
   from the realm file: re-run `harden_realm.py`.
