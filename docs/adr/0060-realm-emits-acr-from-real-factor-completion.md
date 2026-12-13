# 0060 — The realm emits `acr` from real second-factor completion (supersedes ADR 0045 item 18 only)

- Status: Accepted
- Date: 2026-12-10 (renumbered from a duplicate 0055)
- Related: [0045](0045-keycloak-single-node-no-acr-no-tenant-idps-for-mvp.md)

Accepted by reviewer 8cfc33, 2026-12-10. Supersedes **only** item 18 of ADR 0045 ("no `acr` check"). The rest of ADR 0045 stands.

## Context
Joined customer commands call `require_assurance` (FDE minimum 1, ADMIN minimum 2; `identity/request_adapters.py`).
The MVP realm emits no `acr`, so every joined admin write would be refused once joined commands are on. Weakening
the API to match a limited realm is rejected.

## Decision
1. Keycloak emits `acr` via Level of Authentication: password = 1, password + OTP = 2. Mandatory MFA (DEC-MFA) means
   every session reaches 2. The API stays strict.
2. **Invariant: `acr` reflects ACTUAL second-factor completion.** It is derived from the authentication flow
   (LoA conditional subflows), never a static client default or hard-coded map that claims 2 without an OTP step.
3. `acr`, `amr` and `auth_time` move together (ADR 0054): a re-authentication or step-up updates all three.
4. No normal login path may end at `acr` 1 for a user whose role requires 2; the routing-ON acceptance asserts it.

## Consequences
Realm export gains the `acr` client scope and `loa` mapping per client plus the LoA flow; `scripts/e2e/routing_stack.sh`
configures the same for the disposable stack. Acceptance evidence: FDE (acr 1) and ADMIN (acr 2) joined writes pass,
a token without OTP completion is refused for ADMIN.

## Assurance contexts (extension, reviewer directive): computed from the ACTUAL authentication event, never statically assigned, never elevated by token exchange
- **TOTP** = 2. **WebAuthn**: phishing-resistant strong factor, LoA >= 2 defined explicitly in the realm; as sole passwordless factor it still reflects its real strength.
- **SSO / federation**: map the UPSTREAM IdP's `acr`/`amr`; never assume 2. Upstream password-only => 1 in BAM.
- **Refresh**: preserves the session's assurance and `auth_time` (ADR 0054); never elevates (acr 1 stays 1).
- **Enrollment**: adding a factor grants no elevated assurance unless that factor is exercised/challenged in-session.
- **Recovery (password/MFA)**: never a backdoor. A password reset is single-factor unless a real second factor completes; a recovery code reflects only what it is and never grants Super-admin-level assurance.
- **Super-admin**: strongest preserved - full MFA, acr 2 mandatory, operator grants (ADR 0049); no refresh, recovery or federation shortcut.
Acceptance (routing-ON): no-OTP ADMIN refused; refresh does not elevate; federated token reflects upstream acr; recovery does not elevate.
