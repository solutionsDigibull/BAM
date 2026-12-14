# 0049 — The super-admin has no customer UI; platform operations are internal-only and hardened

- Status: Proposed
- Runtime: operator tool only (`identity/tenant_cli.py`); the internal client and step-up are not built
- Date: 2026-12-08
- Related: #1270, #1279, #1408, ADR 0002, 0004, 0050; audit 2026-12-07

Written to close the audit gap of 2026-12-07: issues #1270, #1279 and #1408 refer to this ADR, which
was never merged.

## Context

Tenant creation, suspension and the first administrator of a tenant are platform powers. The
customer-facing API and portals serve tenant administrators and FDEs. Putting platform powers behind
a public portal client makes a single phished or stale super-admin token a platform-wide incident,
and the removal of the tenant API (#1235/#1236) left no sanctioned way to onboard a tenant (#1270).

## Decision

1. **No super-admin UI in the customer portals.** The role exists for platform operations and is not
   assignable through the customer API (`AssignableRole` stays `sbam-admin | sbam-fde`).
2. **Platform operations are internal-only.** Until the internal client below exists they run as an
   audited operator tool on the host: `python -m sbam_api.identity.tenant_cli` (create, list,
   suspend, reactivate a tenant, invite its first administrator). Every change names the operator in
   the audit log; a suspension ends the tenant's Keycloak sessions through the identity relay.
3. **A dedicated confidential client `sbam-internal`** (device-authorization flow, MFA enforced, no
   SPA) is the target for any future HTTP surface for these operations (#1279).
4. **MFA step-up at the API** for super-admin calls: an authentication-context signal and an
   `auth_time` no older than 15 minutes (`identity/assurance.py::require_assurance`).
5. **Operator grants are stored and revocable** (#1408): a revoked super-admin loses power on the
   next request, not when the token expires.
6. **First super-admin bootstrap is a documented, two-person procedure**
   (`docs/runbooks/tenant-and-super-admin-bootstrap.md`), never a seeded account in a deployed realm.

## Consequences

- Onboarding a tenant needs an operator with host access, not a portal click. That is deliberate.
- The operator tool writes with the platform's database authority, so it must run only from the
  operations host; it never listens on a network port.
- #1279 (internal client and step-up) and #1408 (grant storage) remain open and are prerequisites
  for exposing any of this over HTTP.
