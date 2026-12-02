# Disposable assurance fixture foundation

These helpers define the isolated realm used by the Email OTP integration rehearsal (#1330).
They do not activate production login policies. `realm_assurance.configure` builds explicit
Keycloak LoA1 email verification and LoA2 TOTP subflows, disables password/implicit grants on
the two fixture clients, requires PKCE S256, and uses Keycloak's standard signed ACR mapper.
It preserves unrelated realm configuration and is deterministic on repeated calls.

`apply_assurance.apply` accepts a fixture admin client and BAM's existing `harden_realm` module.
It creates and verifies the flow before binding clients, preserves the previous flow, refuses
conflicting definitions/configuration, and performs no writes on an unchanged repeat. It has
no CLI, HTTP client or credential source. The caller owns disposable resources and cleanup.
A partially created flow is rejected on retry; discard and recreate the disposable realm.

Run the protocol/configuration regressions from `server`:

```sh
uv run pytest tests/unit/test_keycloak_assurance_fixture.py
```

These tests use an in-memory admin protocol emulator and the existing actual flow builder.
Real Keycloak/PostgreSQL/Mailpit browser, PKCE, signed-token and live-grant verification is the
separate runtime rehearsal in #1330. Client ACR policy alone does not establish account-role
policy across clients, recovery, SSO or refresh flows; those cases must pass before enabling
production enforcement. No account provisioning, target mailbox verification or Vault wiring
is supplied here.

## Disposable runtime rehearsal (#1330)

Preload `postgres:16.15-alpine`, `axllent/mailpit:v1.30`, and a local provider image built from
`compose/keycloak/email-otp/Dockerfile` with that directory as its build context. The runner
uses cached images only (`--pull=never`). From the repository root, after `cd server && uv sync --locked`:

```sh
bash compose/keycloak/email-otp/verify/run-login-rehearsal.sh "$PWD/server/.venv/bin/python"
```

The default provider tag is `bam-keycloak-email-otp:issue1328`; override
`BAM_KEYCLOAK_TEST_IMAGE` for another locally built provider image. The runner creates private
PostgreSQL/Mailpit/Keycloak resources with bounded memory, loopback ephemeral host ports,
synthetic accounts/keys and a short-lived trusted HTTPS certificate. It removes its own
containers/network/tmpfs files on success or failure, and refuses optimized Python. Cleanup
continues after an individual removal failure and reports failure rather than a clean exit.

The fixture uses explicit standard mappers for signed boolean `email_verified` and original
`auth_time`. The preserved base realm omitted these mappings; the real BAM assurance guard
correctly rejected its tokens. Canonical realm rollout remains separate (#1279). This harness
uses the actual `TokenVerifier` and `require_assurance`, tests refresh age against the original
authentication, and performs live tenant/role/deactivation checks against synthetic PostgreSQL
tables. It does not claim production repository, invitation, password-reset or Vault activation.

The runtime scenarios cover admin email OTP+TOTP/ACR2, FDE email OTP/ACR1, wrong OTP and same-browser
three-attempt recovery, idempotent realm upgrade, password-grant and ID-token refusal, plus live
tenant/membership revocation. Offline harness checks run with
`uv run pytest tests/api/test_1330_login_rehearsal.py` from `server`.
Resource names are reserved before Docker creation, and cleanup verifies the per-run ownership
label before removal. An interrupted creation or an unrelated name collision must not authorize
removing another task's resources.

The fixture uses a dedicated bridge with loopback port publication, not an egress-denied network. Docker 29 suppresses the required published ports on an internal bridge; the fixture must reach its services from the host. No LAN or Internet egress-isolation claim is made.
