# Tenants, first administrators and the first super-admin

Audit 2026-12-07 (R5, R6). Written for ADR 0049: platform operations are internal-only. Run these on
the operations host with the API's environment (`DATABASE_URL`, `KEYCLOAK_ADMIN_CLIENT_SECRET`,
`KEYCLOAK_ISSUER`). Nothing here is reachable from the internet.

## Create a tenant and its first administrator

```
cd server && python -m sbam_api.identity.tenant_cli create \
    --name "Acme Corp" --operator <your-name> --admin-email boss@acme.example
```

This (1) inserts the tenant row, (2) creates the Keycloak Organization whose alias is the tenant id,
(3) writes a `TENANT_CREATED` audit row naming you, and (4) sends the normal BAM invitation to the
first administrator. If Keycloak refuses, no tenant row is kept. If only the invitation fails (mail
settings, an address typo), the tenant exists; send it again with

```
python -m sbam_api.identity.tenant_cli invite-admin --tenant-id <uuid> --email boss@acme.example --operator <you>
```

## List, suspend, reactivate

```
python -m sbam_api.identity.tenant_cli list
python -m sbam_api.identity.tenant_cli suspend    --tenant-id <uuid> --operator <you> --reason "unpaid"
python -m sbam_api.identity.tenant_cli reactivate --tenant-id <uuid> --operator <you> --reason "paid"
```

A suspended tenant's requests are refused (403 `TENANT_SUSPENDED`) on the next request. Every user is
queued for the identity relay, which ends their Keycloak sessions within about a minute; their
accounts stay enabled, so reactivation restores access without touching each user. A repeated
command changes nothing and writes no second audit row.

## The first super-admin (deployed realm)

A deployed realm imports with no users. Two people, so no single person holds the only key:

1. Person A creates the user in the Keycloak admin console (reached over the operations network, not
   the public host): username, a temporary password, `requiredActions` = update password and
   configure OTP.
2. Person A grants the realm role `super-admin`. The user is NOT added to any Organization.
3. Person B signs in as that user, completes the password change and OTP enrolment, and confirms the
   role in the account's role mapping.
4. Repeat 1-3 for a second super-admin. Keep two; record both in the operations register.
5. Never reuse the development seed password; `compose.deploy.yaml` clears it.

Until `#1279` ships, a super-admin token cannot act on tenants over HTTP. Tenant administration is
the operator tool above.

## Erase a person (right to erasure)

Deactivate the user first (admin portal), then:

```
python -m sbam_api.identity.tenant_cli erase-user --tenant-id <uuid> --user-id <uuid> --operator <you> --reason "request 2026-12-08"
```

The Keycloak account is deleted only if this was the person's last live membership (the account is
global; another tenant keeps theirs). The tenant's mirror row, project assignments, invitations and
queued mail to the address are scrubbed and one audit row without personal data is written. Earlier
audit rows are append-only and still hold the address; see `docs/security/audit-2026-12-07-traceability.md`.
