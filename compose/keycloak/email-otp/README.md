# Keycloak Email OTP provider

This package compiles an authenticator against the Keycloak 26.8.0 runtime libraries and installs it in an optimized Keycloak image. The Docker build compiles the Java source in its build stage. It also runs deterministic Java tests for expiry, resend cooldown and invalidation, valid and replayed codes, email binding, address dispatch limits and unverified email rejection. Runtime registration uses the provider ID `bullm-email-otp`.

Build from the repository root.

```sh
docker build -t bam-keycloak-email-otp:local compose/keycloak/email-otp
```

Supply a dedicated 32-byte random key encoded as 64 hexadecimal characters at `/run/secrets/login_otp_hmac_key`. The Keycloak runtime user must be able to read the file. The identity provisioning API uses a separate key. The authenticator requires a verified email address and realm SMTP configuration.

The image build runs the provider tests against the pinned Keycloak interfaces. The tested boundaries include code expiry, resend cooldown, replay, email/user/session binding, recipient dispatch limits, and rejection of an unverified inbox.

A real disposable Keycloak/PostgreSQL/Mailpit rehearsal has verified browser authorization using PKCE, admin TOTP and signed assurance, tenant claims, and same-browser session recovery. The reusable realm/API integration runner is tracked in issue #1330 and preserved on the local branch 1328-assurance-verification-preserved.

Production realm rollout, API authorization wiring, profile-specific secret delivery and release publishing remain separate integration work.
