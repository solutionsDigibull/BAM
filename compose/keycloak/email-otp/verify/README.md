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
