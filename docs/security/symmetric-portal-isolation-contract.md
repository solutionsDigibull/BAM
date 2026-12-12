# Symmetric portal isolation CONTRACT (RED, a37f03, 2026-12-12) — SF-F2

Status: **APPROVED as the intended security contract (spec owner, 2026-12-12).** Supersedes the
one-directional observation `SF-F1-OBS`. **Implementation RED-APPROVED (a37f03, 2026-12-12):** `core/auth.py`
diff reviewed (+24/-6, guards only) — role → `require_portal_client` (positive azp allowlist) → tenant, each
layer object-independent (403 wrong-portal / later 401 step-up / concealed 404 stay oracle-free); super-admin
admitted by its real `azp=sbam-admin` (no role exception); `fde()` positive `{sbam-fde}` match closes the old
generic bypass. Commit once the full PG gate + two-direction tests are green.

**`require_azp=False` interaction (dev-only opt-out, #795):** with SF-F2, an `azp`-less token (which the
dev-only `keycloak_require_azp=False` lets verify) is WRONG_PORTAL on EVERY portal surface — it can reach only
non-portal surfaces (`authenticated`/`internal`/`verified_identity`). This is strictly MORE restrictive (the
intended "non-portal azp refused everywhere"), not a bypass; KEEP it. In deployed envs `require_azp=True`, so
no impact. A dev tool that relied on `azp`-less tokens reaching portal routes must present a real portal `azp`
(dev ergonomics, not a security change). Targeted hardening of `core/auth.py` route guards — **NOT** an
auth-architecture change: same OIDC clients, same azp allowlist, same session/membership machinery; only the
per-surface client binding is made symmetric. Does not interrupt the writer-migration batches.

## Decision
A portal token must only reach its own portal's APIs, **even when the principal holds both roles**:
- an **FDE-portal token (`azp = sbam-fde`) must NOT reach admin APIs** (NEW — the gap SF-F1-OBS found);
- an **admin-portal token (`azp = sbam-admin`) must NOT reach FDE APIs** (already enforced, SF-F1).
A dual-role user crosses portals only by switching through the correct OIDC client (re-auth → a new token
with the correct `azp`), with server-side session rebinding and current role/membership re-verified every
request. A **copied/stolen** FDE token keeps `azp = sbam-fde`, so it still cannot reach admin APIs — the
blast-radius reduction this contract exists for.

## Client identity model (unchanged; no new clients, no allowlist change)
- `ADMIN_PORTAL_CLIENT = "sbam-admin"` (admin portal). ADD `FDE_PORTAL_CLIENT = "sbam-fde"` (FDE portal) as
  an explicit constant — symmetric to the admin one; today the FDE guard only tests the negative.
- The verifier already enforces the azp allowlist (`keycloak_clients = ["sbam-admin","sbam-fde"]`,
  `require_azp = True`): a token with no/unlisted `azp` is refused at verification. The guards below add the
  **per-surface** client binding on top of that.
- **Super-admin** authenticates through the admin portal client (`azp = sbam-admin`) — so admin/super-admin
  surfaces bind to `sbam-admin`. No "super-admin bypasses the client check" rule — it is admitted because its
  token legitimately carries `azp = sbam-admin`, not by a role exception.
- **Service identities** (signed-URL routes, hook secrets, the tus HMAC webhooks, internal callers) use
  `internal()` / their own credential and carry **no OIDC user token / no `azp`**. They are OUT of the portal
  model by construction — not a bypass of the portal guards, and no generic role/azp escape is added.

## Required guards (`core/auth.py`) — positive allowlist, no generic bypass
- **`admin()`** (tenant-scoped `/admin/...`): require `roles & {sbam-admin, super-admin}` **AND**
  `client_id == ADMIN_PORTAL_CLIENT`. Else `wrong_portal()` (and `tenant_id` present, as today).
- **`fde()`** (`/projects/{id}/...`): require `ROLE_FDE in roles` **AND** `client_id == FDE_PORTAL_CLIENT`
  (tighten from the current `client_id != ADMIN_PORTAL_CLIENT`, which would admit any non-admin client — a
  generic bypass; the positive match removes it). Else `wrong_portal()`.
- **`super_admin()`** (`/admin/tenants`): require `ROLE_SUPER_ADMIN in roles` **AND**
  `client_id == ADMIN_PORTAL_CLIENT`. Else `wrong_portal()`.
- **`admin_or_fde()`** (shared read, e.g. `/admin/filetypes`): require a qualifying role
  (`sbam-admin|super-admin|sbam-fde`) **AND** `client_id in {ADMIN_PORTAL_CLIENT, FDE_PORTAL_CLIENT}` (both
  portals read it; any other client is refused). Else `wrong_portal()`.
- **`authenticated()`** (`/me`), **`verified_identity`** (workspace list/select), **`internal()`**: UNCHANGED
  — identity/account/service surfaces, not portal-scoped. `verified_identity` keeps its super-admin refusal.
- Prefer one small helper `require_portal_client(user, {allowed azp})` reused by the four guards, so the
  binding is defined in one place (no copy-paste drift). No change to `keycloak_clients` / settings.

## Preserve (must keep passing)
- Legitimate switch admin→fde and fde→admin: the switch signs in through the OTHER OIDC client (the SF-06
  fix), server rebinds the session, and the next request carries the correct `azp` → succeeds. Verify BOTH
  directions end-to-end.
- Every request still re-verifies tenant active, membership/role granted in that tenant (`effective_roles`),
  and the session lease — the `azp` binding is ADDITIONAL, never a substitute.

## Mandatory acceptance (independent, both directions)
- **Positive:** admin-client + admin role → `/admin/*` 200; fde-client + fde role → `/projects/*` 200;
  super-admin (admin client) → `/admin/tenants` 200 and tenant `/admin/*` 200; both portals →
  `/admin/filetypes` 200.
- **Negative (both directions):** fde-client (dual-role) → `/admin/projects` **WRONG_PORTAL** (NEW);
  admin-client → `/projects/*` WRONG_PORTAL; a token whose `azp` is neither portal client → refused on every
  portal surface.
- **Copied token:** a dual-role user's fde-client token replayed against admin APIs → WRONG_PORTAL (azp
  binding holds even though the role is real).
- **Stale session:** role removed in SBAM → stripped next request (not reachable even on the right client);
  revoked/expired session → 401. Independent of the azp check.
- **Switch:** admin→fde→admin round-trip, each step on the correct client → each portal's APIs succeed only
  after the matching switch; the pre-switch token does not reach the post-switch portal.

## Scope / RED
Guard logic only (4 functions + 1 constant + 1 helper); no settings/grant/RLS change, so **conforming
implementation is pre-authorized by this contract** — but it is a privilege boundary, so the builder sends me
the guard diff + the tests for a light RED confirm before it lands. Any attempt to add a role-based or
client-based GENERIC bypass, or to touch `keycloak_clients`/the verifier, returns to RED.
