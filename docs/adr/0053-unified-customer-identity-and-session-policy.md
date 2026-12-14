# 0053 — Unified customer entry with distinct authority and durable session limits

- Status: Proposed
- Runtime: foundation only; enforcement and rollout pending acceptance
- Date: 2026-12-04
- Related: #1411, #1265, #1267, #1279, ADR 0048, 0050, 0051 and 0025

## Context

The user authorizes one customer-facing login, separate account lifecycles, stricter session
limits and phishing-resistant privileged authentication without rewriting valid identity work.
Two customer OIDC clients currently enforce portal context. Existing Auth.js rolling cookie
expiry and Keycloak refresh activity do not establish human inactivity. Internal operator
authority must not be inferred from customer portal roles. Consolidating pages must not change
these security boundaries or bypass accepted invitation/provisioning checkpoints.

## Decision

Retain Keycloak as credential authority, PostgreSQL and Temporal, both customer OIDC clients,
and ADR 0048/0050 provisioning and approval invariants. Build one neutral `/login` entry and a
server-authorized customer context resolution stage. Before a token can select a tenant or
workspace, verify issuer, audience, client, current tenant/membership and effective grants.
An untrusted path, email domain, workspace ID or role selector is a request, never authority.
Preserve deep links with existing same-origin/portal callback checks and legacy login routes
during migration. Passwords, login OTP, TOTP and passkey ceremonies stay in approved Keycloak
flows. No internal Super-admin UI or automatic elevation through customer entry.

Add authoritative session state behind a stable port, initially PostgreSQL. Record issuer,
subject, Keycloak sid, application session/client/context, authentication time, last accepted
interactive activity, issued policy caps, grant epoch, version and revocation. Never record raw
tokens. Unknown interactive sessions fail closed after gated enrollment; machine tokens require
a separate explicit policy. Current optional sid behavior is compatibility debt, not a safe
fallback for a newly enforced session policy.

| Scope | Idle | Absolute | Access token | Privileged freshness |
|---|---|---|---|---|
| FDE | 30 min | 12 h | 5 min | 5 min |
| Tenant Admin | 10 min | 8 h | 2 min | 2 min |
| Internal Super-admin | 5 min | 4 h | 2 min | 2 min |

These are configurable rollout defaults, not claims about current deployed configuration.
Shortest applicable role limits win; existing issued caps cannot lengthen after demotion or a
configuration change. A newly granted privilege requires fresh appropriate authentication and
a new authorized context, not a broader lease inferred from a new role. No remember-me or
offline access is added. Refresh `iat` never replaces signed `auth_time`.

Qualifying activity is an intentional authenticated command or explicit Continue action on a
CSRF-protected, bounded endpoint. Exclude polling, refresh, prefetch, streaming, WebSocket
heartbeats and worker execution. Browser timestamps and `isTrusted` are not proof of human
presence. Automated callers can simulate activity; document this threat and use stronger
reauthentication rather than claiming a perfect human detector. Touch only an unexpired,
unrevoked, version-matching session with a trusted server timestamp in one transaction. Absolute
expiry never moves. Full active reauthentication creates a new lease; ordinary in-session
step-up has a separate timestamp and cannot move the absolute anchor. Atomic enrollment retains
prior idle/revocation history even after cookie deletion; silent SSO with unchanged auth_time
cannot recreate a fresh idle window. The app lease ID and Keycloak sid are distinct immutable
bindings. Persist cumulative effective policy caps, including on background-only decisions.

At expiry, lock protected UI, stop authenticated polling and require Keycloak reauthentication.
Warnings never extend sessions. Keep private drafts scoped to tenant/user/project/base version;
do not autosubmit after reauthentication or reveal a previous user's draft. Other devices have
independent application sessions; tabs sharing one session share its authoritative deadline.
Use server broadcasts/refetch for UX, never browser timers as the enforcement boundary.

Local revocation must commit before authoritative success is reported. Retry remote Keycloak
termination after commit, with tombstones/epochs lasting through possible refresh uncertainty
and absolute expiry. IdP backchannel/admin logout, principal and membership changes must feed
the same authority. Privileged checks re-read current grants without a cache grace period.
Existing best-effort logout and one-hour sid denylist remain documented gaps until replaced.

Require fresh signed assurance plus exact-operation confirmation for privileged create/promote,
MFA reset, permission expansion, critical configuration, key rotation and destructive commands.
Bind actor, session, tenant/operator scope, purpose, exact target and immutable canonical request
to the approval; changes invalidate it. Recipient verification is separate. Revalidate authority
after blocking locks and immediately before execution/publication. Accepted asynchronous work
does not require the operator to keep a browser open, but current authority must remain valid
at every ADR 0050 checkpoint. Independent second-person approval is the target for internal
operator provisioning/recovery; bootstrap and break-glass exceptions need an audited, explicit
procedure before enabling them, not an implicit self-approval path.

## Alternatives and tradeoffs

- A single public OIDC client would simplify routing but breaks the current API client-context
  boundary. Preserve both clients until an equivalent policy has real signed-token acceptance.
- Relying on IdP/cookie idle is simpler but refresh traffic can keep it alive. Durable app
  deadlines add indexed reads and transaction work; required for the requested semantics.
- Database-per-user or an immediate principal/membership schema rewrite adds migration risk
  without solving login consolidation. Keep existing IDs and tenancy; define ports and simulate
  alternative placement with synthetic fixtures before choosing any new topology.
- Email codes are not phishing-resistant and are not NIST-approved out-of-band authentication.
  Preserve the mandatory step as existing policy; migrate privileged assurance toward verified
  WebAuthn with user verification, preferably device-bound hardware keys for operators. TOTP
  remains until enrollment, recovery and downgrade-prevention acceptance is complete.

## Implementation boundary

The accompanying `identity/session_policy.py` is a pure decision component. It registers no
route, store, middleware, realm change or consumer. Its tests cannot demonstrate distributed
atomicity, authentic browser activity, deployed session enforcement or production readiness.
Adapters must persist tightened caps, lock state, enforce version checks and couple API/refresh/UI
before enabling this policy. Delivery sequence, threat model, OTP evidence and acceptance gates
are in [the implementation contract](../security/unified-identity.md).

## Sources

- [NIST authenticator requirements](https://pages.nist.gov/800-63-4/sp800-63b/authenticators/):
  distinguishes authenticator strength and excludes email from out-of-band authentication.
- [NIST session management](https://pages.nist.gov/800-63-4/sp800-63b/session/): RP and IdP
  sessions have independent lifetimes; authentication freshness is separate from session activity.
- [Keycloak administration](https://www.keycloak.org/docs/latest/server_admin/): session/client
  timeouts, refresh reuse, authentication flows, WebAuthn and required actions. Validate against
  the project's pinned Keycloak version in a disposable realm; latest documentation alone is not
  deployed-behavior evidence.
