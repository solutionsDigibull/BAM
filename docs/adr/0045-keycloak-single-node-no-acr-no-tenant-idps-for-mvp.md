# 0045 — Keycloak runs as one node for the MVP; no `acr` step-up on the admin API; no per-tenant identity providers

- Status: Accepted
- Date: 2026-11-23
- Related: issue #795 (items 16, 18, 19), ADR 0002 (one realm with Organizations), #544 and #561 (admin MFA), #660 (JWKS bulkhead), #1038 (Keycloak alerts), PLAN §28 release acceptance targets

## Context

The Keycloak audit (#795) left three decisions open:

- **16, single node or HA.** Keycloak runs as one container per environment (`compose/compose.deploy.yaml`) on the
  shared Postgres. Every sign-in and token refresh goes through it.
- **18, an `acr` claim on `/admin/*`.** The admin portal could require a step-up authentication level in the token,
  checked by the API, on top of the roles.
- **19, per-tenant identity providers.** A customer may one day want to sign in with its own IdP (Entra ID, Okta).

Facts these decisions rest on:

- PLAN §28: availability **≥ 99.5% during business hours**, excluding planned maintenance; RTO ≤ 8 h; ≥ 10
  concurrent users for the MVP. At 10 business hours on 22 days a month that is about 66 minutes of unplanned
  downtime a month.
- A Keycloak restart took **69 s** to healthy on a developer laptop (`started in 68.689s`, dev mode, the whole stack on
  one machine). The deploy uses `start` with the same database, so expect the same order of magnitude; measure it on
  the VM before relying on it.
- Keycloak 26 keeps user sessions in the database (persistent user sessions are on by default), so a restart signs
  nobody out.
- While Keycloak is down, the API keeps verifying access tokens with its cached JWKS (10 min, `core/auth.py` `Jwks`,
  #660), and an access token lives 300 s. What stops is new sign-ins and token refresh: a user who is active through
  a restart of about a minute sees at most one failed refresh.
- Admins already sign in with a second factor: the deployed `browser-mfa` flow asks TOTP or WebAuthn of every user who
  holds `sbam-admin` or `super-admin` (`render_realm.py --mfa admins`, enforced on existing realms by
  `harden_realm.py`, #544 and #561).
- Tenancy is one realm, `bullm`, with one Keycloak Organization per tenant (ADR 0002). The organization alias is the
  tenant id, which reaches the API as the `tenant_id` claim; the API scopes every query by it.

## Decision

| Item | Decision |
|---|---|
| 16 | **One Keycloak node for the MVP.** A restart costs about a minute of failed sign-ins and refreshes, well inside the 66-minute monthly budget, and signs nobody out. HA (two or more nodes) is not built now. |
| 18 | **Declined for the MVP: no `acr` check on `/admin/*`.** The realm already forces the second factor on every admin sign-in, so every admin token comes from an MFA session; an `acr` check in the API would re-check the same fact. |
| 19 | **Declined for the MVP: no per-tenant identity providers.** Tenants sign in with Keycloak accounts in the one realm. What building it would take is written below, so it can be planned when a customer asks. |

### 16. When to move to HA

Build a two-node Keycloak when any of these becomes true:

- the availability target moves past business hours (24/7) or above 99.9%;
- a measured restart on the VM, or the restarts a month (upgrades, patches), no longer fit the downtime budget;
- more than one application VM serves SBAM, so one Keycloak would be a single point of failure behind a redundant
  front;
- sign-in load: Keycloak CPU above 70% during business hours for a week (Keycloak metrics are on the management port,
  #795 D1; the alert is #1038).

What HA would take: two `keycloak` replicas behind the proxy (no sticky sessions needed), Keycloak 26's default
database-backed clustering (JDBC_PING) on the shared Postgres, and a Postgres that is itself redundant. Without the
last, two Keycloak nodes only move the single point of failure.

### 18. When to revisit `acr`

Add an `acr` (or `amr`) check when an admin action needs a fresher or stronger factor than the session's sign-in
(step-up for one dangerous action, for example deleting a tenant), or when admins may sign in through an external IdP
(item 19) whose MFA SBAM cannot see in the realm's flow. Then: a `loa` mapping in the realm's flows, an `acr` claim
mapper on `sbam-admin`, and an API dependency that refuses an admin token below the level.

### 19. What per-tenant IdPs would take

- One Keycloak **identity provider** per tenant (OIDC or SAML) in the `bullm` realm, linked to that tenant's
  Organization. Keycloak 26 Organizations support linked IdPs and route a user by email domain.
- **Account linking and first-login flow**: a first-broker-login flow that joins the brokered user to the tenant's
  Organization (so the `tenant_id` claim stays right), maps the customer's groups to `sbam-fde` or `sbam-admin`, and
  never lets an email domain claim another tenant.
- **Admin API and UI** for a tenant admin to register its IdP (client id, secret, discovery URL), stored through the
  `sbam-api-admin` service account, which would then need `manage-identity-providers` (today it does not have it).
- **Offboarding**: users disabled at the customer's IdP must lose SBAM access; that needs back-channel logout or a
  periodic sync, and the API's DB status check (A-04) for the gap.
- **MFA**: the customer's IdP owns the second factor, so item 18's `acr` check comes with it.

## Consequences

- One Keycloak container per environment stays; its restart is a planned-maintenance event. The restore drill checks
  the realm after a restore (`docs/runbooks/restore-drill.md`).
- Admin MFA keeps living in the realm's flows, not in the API.
- Every tenant user is a Keycloak account in `bullm`; customers who need their own IdP are a future story under the
  E2 epic, with the work above as its starting point.
- Signing-key and client-secret rotation stay manual procedures: `docs/runbooks/keycloak-key-rotation.md`.
