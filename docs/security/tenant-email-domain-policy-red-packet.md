# Tenant email-domain policy: RED packet (draft, not accepted)

Status: DRAFT for independent review. Nothing here is implemented or merged. It adds a new table, new authority
routines and RLS, which are RED (never self-approved, isolated branch, independent acceptance).

## 1. What it is
Each tenant can restrict which email domains may be INVITED. BAM stays invitation-only: no self-registration,
no domain-based auto-membership. Eligibility is not ownership, not mailbox verification, not approval and not MFA.

Keycloak's organisation-domain ownership is NOT used (a domain can belong to one organisation per realm, so two tenants
could not both allow gmail.com). The policy lives in BAM PostgreSQL, which is authoritative.

## 2. Data model (proposed, migration 0118 or next free)
- `tenant_email_policy(tenant_id PK, mode ENUM('any','allowlist'), allow_external_exceptions bool, row_version, updated_at, updated_by)`
- `tenant_email_domain(tenant_id, domain, kind ENUM('public','company'), added_by, added_at, PRIMARY KEY(tenant_id, domain))`
  `domain` stored normalised: lower-case, IDNA (UTS 46) A-label, no trailing dot, exact match only.
- `tenant_email_exception(tenant_id, email_hash, ...)` only if exceptions are enabled (later increment).
- `platform_email_policy` (single row set): platform-wide denied domains that no tenant can override.
- `domain_verification` is NOT built. Verified ownership is a documented future extension; public domains never confer it.
- Default for existing tenants: `mode='any'` (no lock-out); an operator or tenant admin opts in.

## 3. Rules
1. Domain = text after the last `@`, normalised as above; reject malformed, empty labels, IP literals, trailing dots, `@` in the domain, over-length.
2. Exact match only. `evil-gmail.com`, `gmail.com.evil.com`, `sub.gmail.com` do NOT match `gmail.com`.
3. Platform denylist is checked first and cannot be overridden by a tenant.
4. Recheck at final activation, not only at invite time: an invitation created before a policy change must not activate if now ineligible.
5. A removed domain: new invitations refused, ineligible pending invitations cannot activate, affected existing members are LISTED; revoking them is
   an explicit audited admin action through the existing deactivate/erase procedures. No silent deletion of global accounts or other tenants' memberships.
6. Policy changes need current admin authority, privileged step-up (recent authentication/acr), `If-Match` row version, and one atomic audit row
   written in the same transaction as the change.

## 4. Enforcement points (each calls one shared `email_policy.check(tenant_id, email)`)
| Path | File |
|---|---|
| Invite user | `identity/service.py invite_user`, `identity/joined.py invite_via_runtime` |
| Invitation create (admin) | `invitations/router.py create_invitation` |
| Existing-account invitation | `invitations/router.py invite_existing_account` |
| Accept invitation / membership | `invitations/service.py accept`, `accept_membership`; `repository.activate_invited` |
| Admin approval | approval executor (routed SOW/membership approval) |
| Temporal provisioning/activation | `workers identity/invitation_provisioning_relay`, `db/invitation_provisioning` |
| First admin invite | `identity/tenant_admin.py invite_first_admin` (operator tool; platform denylist only) |
| Verified email change | `identity/service.py` mirror update (USER_EMAIL_CHANGED) |
| Imports/other provisioning | `identity/seed.py`, `tenant_cli.py` (documented exemption: operator tools) |

Routed path: under DB_ROUTING the check must be a restricted-authority routine (security definer, fixed search_path, exact grants, RLS by tenant),
called inside the same joined command as the membership transition, with the policy row locked `FOR SHARE` so a concurrent policy change serialises.

## 5. API and UI
- `GET /admin/org/email-policy`, `PUT /admin/org/email-policy` (If-Match, step-up), `GET /admin/org/email-policy/impact` (pending invitations and members affected).
- Tenant Admin -> Organisation Settings -> Security: mode toggle, domain list with public/company tags, add/remove, impact table with per-row "Revoke membership".

## 6. What this packet does NOT include
DNS ownership verification, enterprise SSO, domain-based auto-join, external-email exceptions (increment 2).

## 7. Open items for the reviewer
- New SQL routines and grants (RED), interaction with 10e850's `candidate/email-relay-routed` grants on `email_outbox`/`invitations` (must not conflict).
- Final activation re-check inside the routed joined command.
- Whether the platform denylist ships empty.

## 8. Tests required before acceptance
Normalisation/IDN, suffix bypasses, two tenants both allowing gmail.com, cross-tenant isolation (RLS), unauthorised policy change, step-up required, audit atomicity,
pending-invitation recheck, concurrent policy change vs activation (PG), email change, existing-account invitation, routed negative tests (wrong principal, wrong tenant).
