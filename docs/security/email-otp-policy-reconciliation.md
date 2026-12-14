# Login email OTP: what the documents say, and what is implemented

Status: **OPEN-OWNER-DECISION.** Nothing here changes behaviour. The ADR files are not edited; this
note only puts the conflicting statements side by side so the owner can decide.

## The contradiction

Three documents disagree on whether a mandatory email OTP at Keycloak login is policy that already
exists.

ADR 0045 (Accepted, 2026-11-23, `docs/adr/0045-keycloak-single-node-no-acr-no-tenant-idps-for-mvp.md`)
describes admin sign-in as TOTP or WebAuthn only, and declines an `acr` step-up:

- line 30: "Admins already sign in with a second factor: the deployed `browser-mfa` flow asks TOTP or WebAuthn of every user who"
- line 31: "holds `sbam-admin` or `super-admin` (`render_realm.py --mfa admins`, enforced on existing realms by"
- line 41: "| 18 | **Declined for the MVP: no `acr` check on `/admin/*`.** The realm already forces the second factor on every admin sign-in, so every admin token comes from an MFA session; an `acr` check in the API would re-check the same fact. |"

ADR 0053 (Status: Proposed, `docs/adr/0053-unified-customer-identity-and-session-policy.md`) treats the
email step as existing:

- lines 90-91: "- Email codes are not phishing-resistant and are not NIST-approved out-of-band authentication."
  / "  Preserve the mandatory step as existing policy; migrate privileged assurance toward verified"

`docs/security/unified-identity.md` repeats it as current policy, in the lifecycle table and the
factor table:

- line 12: "| Login | Keycloak password and mandatory email OTP under current policy; accepted membership and assigned-project checks | Keycloak mandatory email OTP plus TOTP under current policy, current admin grant and matching client | Separate internal client/assurance path; never customer portal; phishing-resistant target |"
- line 100: "| Email login OTP | Existing mandatory step; phishable and not approved NIST out-of-band authentication | Preserve until verified migration; do not count as phishing resistance |"

The MFA runbook (`docs/runbooks/mfa-and-recovery.md`) lists FDE and admin second factors as TOTP or a
WebAuthn key and says only: "Email verification (`verifyEmail`) and the approval OTP (ADR 0050) are
untouched." It never mentions a login email OTP.

ADR 0050 (Accepted, `docs/adr/0050-account-approval-and-durable-provisioning.md`) is the document
that wants the step, and it also says when it may be switched on:

- line 9: "The requested identity lifecycle requires privileged approval, mandatory login email OTP,"
- line 38: "6. Login OTP stays in Keycloak before tokens are minted. Password-reset/setup and direct grants"
- lines 40-41: "this extends ADR 0045's earlier decision not to check ACR. Explicit browser flow and backend" /
  "   enforcement must land together and be tested with real signed tokens before enabling this policy."

So ADR 0050 itself calls the login OTP a requirement to be enabled later, not a running control,
while ADR 0053 and `unified-identity.md` call it "existing" and "current".

## What is implemented today (checked in this tree)

The login email OTP is **not** enforced by any realm this repository produces.

- `compose/keycloak/realm-bullm.json` has no `authenticationFlows`, no `browserFlow`, and no
  `bullm-email-otp` reference.
- `compose/keycloak/render_realm.py` builds `browser-mfa` from `auth-cookie`,
  `identity-provider-redirector`, `auth-username-password-form`, `conditional-user-role`,
  `auth-otp-form`, `webauthn-authenticator`, `conditional-user-configured` and
  `conditional-credential`. There is no email OTP step in any `--mfa` mode.
- `compose/compose.yaml` and `compose/compose.override.yaml` run the stock pinned Keycloak image
  (`quay.io/keycloak/keycloak:26.8.0@sha256:...`). The `bullm-email-otp` provider is not in that
  image, and a stock-image import of a realm that names it fails at startup. Nothing mounts
  `/run/secrets/login_otp_hmac_key` into Keycloak.
- The provider exists as a build context with its own tests and rehearsal
  (`compose/keycloak/email-otp/`). Its README says: "Production realm rollout, API authorization
  wiring, profile-specific secret delivery and release publishing remain separate integration work."
- Only the key delivery side exists: `scripts/hosting/openbao_runtime.py` requires both
  `otp_hmac_key` and `login_otp_hmac_key` and rejects equal values, and `docs/runbooks/openbao-boot.md`
  says so. Delivering a key is not enforcing the step.

Net effect today: FDE users sign in with a password and then TOTP or a WebAuthn key (`--mfa all`
default); admins likewise; the super-admin uses a WebAuthn key only. No one is asked for an emailed
code at login.

## What deciding this involves

Do not add `bullm-email-otp` to the committed realm. It must not be in the dev file at all, because a
stock Keycloak refuses to start on an unknown authenticator.

If the owner decides the step is required, the prerequisites are:

1. Build and run Keycloak from the `compose/keycloak/email-otp` image instead of the stock one, in
   every compose profile that renders a deployed realm.
2. Mount a dedicated `login_otp_hmac_key`, readable by the Keycloak user and distinct from the API's
   approval key.
3. Realm SMTP configured (`harden_realm.py`), and a verified email on every user: the authenticator
   rejects an unverified inbox.
4. A new render mode in `render_realm.py` (for example `--email-otp`), plus a `harden_realm.py` step
   for existing realms, with `bullm-email-otp` added to the allowed authenticators in the unit tests.
5. API-side enforcement of signed assurance landing in the same change (ADR 0050 item 6), which also
   reopens ADR 0045 item 18 (`acr`).
6. A migration for existing users, so nobody is locked out.

If the owner decides it is not required, the fix is to correct ADR 0053 and `unified-identity.md`
(and the "Login" rows and the factor table) so they stop calling it existing policy.

## Decision needed

**OPEN-OWNER-DECISION:** is a mandatory login email OTP (a) required policy to be built, or (b) not
policy? Until then the documents should be read as: ADR 0045 and the realm describe what runs; ADR
0050, ADR 0053 and `unified-identity.md` describe a target that is not enabled.
