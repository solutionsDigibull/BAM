# Mandatory MFA, enrolment and recovery

Default since this change: `compose/keycloak/render_realm.py` and `harden_realm.py` use `--mfa all`.
Verified against a real Keycloak and a real Chromium with a virtual security key
(`server/tests/integration/test_mfa_defaults_keycloak.py`, `test_a18c_webauthn.py`). No live realm was
changed: the hardener is run by the realm owner (plan first with `--dry-run`).

## Who signs in how

| Account | Second factor | Notes |
|---|---|---|
| FDE (`sbam-fde`) | TOTP or a WebAuthn key | the first sign-in enrols TOTP right after the password |
| Admin (`sbam-admin`) | TOTP or a WebAuthn key | same flow; register a key afterwards in the account console |
| Super-admin | **WebAuthn security key only** | phishing-resistant: no code to relay, no TOTP fallback |

Email verification (`verifyEmail`) and the approval OTP (ADR 0050) are untouched.

## Nobody is locked out by the change

An existing user with no second factor is not refused: the next password sign-in sends them to enrol
(TOTP for FDE/admin, a key for the super-admin) before any token is issued. Roll out in this order:

1. Run `harden_realm.py --dry-run --mfa all` and read the plan.
2. Tell users first (one email): "at your next sign-in you will set up an authenticator app".
3. Ensure at least TWO super-admins exist and each has a key registered BEFORE applying, from a
   session you already hold (see "Keys" below).
4. Apply. Watch Keycloak events `UPDATE_TOTP` / `WEBAUTHN_REGISTER` for the rollout.

`--mfa admins` (legacy) and `--mfa off` stay available as explicit, reviewed choices; the super-admin
key-only rule applies in both `admins` and `all`.

## Recovery

- **FDE or admin lost their authenticator**: an admin of the same tenant, or an operator, removes the
  credential in the Keycloak account/admin console (`Credentials` -> delete the OTP). The next
  sign-in enrols a new one. Record who did it and why in the operations register.
- **Super-admin lost their key**: another super-admin removes the lost key credential and the user
  registers a new key at their next sign-in (password, then register). Never by emailing a code.
- **No super-admin can sign in** (break-glass): a person with the Keycloak MASTER realm admin account
  (separate from the application realm, reached only over the operations network) removes the
  credential or grants a second super-admin. Two people are present, the action is logged by
  Keycloak admin events (kept 30 days, copied to `audit_log` every 5 minutes) and noted in the
  operations register the same day. The master-realm admin password is not stored in the repo or
  the application's environment.

## Keys

Register two keys per super-admin (one in a safe) in the account console (`Signing in` -> `Security
key`). A key registered on the first sign-in counts; the second is added afterwards.
