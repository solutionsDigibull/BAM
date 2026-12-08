# 0054 — Authentication-invalidation horizon alongside principal/family epochs

- Status: Proposed (architectural direction fixed by the owner; independent security review required)
- Runtime: central authority SQL core (`db/auth_write_sql.py`, `db/platform_authority_sql.py`); migration `0105_auth_invalidation_horizon`
- Date: 2026-12-08
- Related: ADR 0053 (unified customer identity and session policy), ADR 0049 (operator authority); CHECKPOINT-20261208; register IMPL-CA

## Context

The interim `SessionEnforcer` enforced "logout everywhere" with a per-user `users.sessions_valid_after`
horizon: an access token whose `auth_time` predated the horizon was refused, even for a *new* IdP
session id. The central authority replaced it with **epochs**: `principal_security_epoch` (global
logout, reset, disable) and family generation (per-session). Epochs revoke *existing* admissions by
version mismatch. But a token carrying a **new sid** has no prior admission, so an epoch bump does not
cover it: epoch-only enforcement would admit a new family whose `auth_time` predates the logout,
weakening the guarantee (`test_on09`, `test_ca_pg14`).

## Decision

Keep **both** mechanisms. Store the authoritative authentication-invalidation horizon in the central
authority as `sbam.global_principals.auth_valid_after` (default `to_timestamp(0)`).

1. Security-sensitive invalidation advances the horizon to the event instant, monotonically
   (`greatest(auth_valid_after, clock_timestamp())`): `bam_auth.revoke_all_v1` (logout everywhere),
   `bam_platform.operator_reset_credentials_v1` (password/MFA reset) and
   `operator_disable_principal_v1`. Each also advances the relevant epoch (unchanged).
2. `bam_auth.admit_session_v1` and `bam_platform.operator_admit_v1` refuse a **newly registered**
   session family whose `auth_time < auth_valid_after` with `stale_authentication`, before creating
   the family. Existing families remain covered by epochs.
3. `auth_time` is trusted only from issuer-verified proof (the gate passes the verified JWT
   `auth_time`); a caller-supplied timestamp is never authority. A future `auth_time` beyond 30s is
   refused, so refresh/reissue/silent-SSO cannot forge freshness.
4. Ties go to the invalidation event: `auth_time` is second-precision (floored JWT claim) while the
   horizon is sub-second (`clock_timestamp()`), so a login in the same wall-clock second as the
   logout is stale; the user re-authenticates and the next second succeeds.
5. The horizon never regresses: the `guard_auth_horizon` BEFORE UPDATE trigger refuses any backward
   move (defence in depth; only the SECURITY DEFINER writers can update the row at all).
6. Checks run under the existing transactional authority and lock order (R0 issuer SHARE, R1
   principal `FOR SHARE`/`FOR UPDATE` as today); no new lock is introduced.

## Consequences

- Logout-everywhere, password reset, MFA reset and disable invalidate prior authentications fully,
  including tokens minted for a new sid just before the event.
- A legitimate re-login requires a genuinely fresh authentication (new `auth_time` after the event),
  matching Keycloak behaviour; tests model the real elapsed time.
- Independent security review is still required; this ADR fixes direction, not approval.
