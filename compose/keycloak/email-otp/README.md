# Keycloak Email OTP provider

This package compiles an authenticator against the Keycloak 26.8.0 runtime libraries and installs it in an optimized Keycloak image. The Docker build compiles the Java source in its build stage. It also runs deterministic Java tests for expiry, resend cooldown and invalidation, valid and replayed codes, email binding, address dispatch limits and unverified email rejection. Runtime registration uses the provider ID `bullm-email-otp`.

Build from the repository root.

```sh
docker build -t bam-keycloak-email-otp:local compose/keycloak/email-otp
```

Supply a dedicated 32-byte random key encoded as 64 hexadecimal characters at `/run/secrets/login_otp_hmac_key`. The Keycloak runtime user must be able to read the file. The identity provisioning API uses a separate key. The authenticator requires a verified email address and realm SMTP configuration.

The following integration rehearsal starts disposable PostgreSQL, Mailpit and Keycloak containers. It uses synthetic credentials on a private Docker network, ephemeral published loopback ports, and a temporary HTTPS certificate. It removes its containers, network and temporary files on exit. Python must provide httpx, PyJWT with cryptography, FastAPI, psycopg and the FastAPI test dependencies, as provided by the server environment.

```sh
BAM_KEYCLOAK_TEST_IMAGE=bam-keycloak-email-otp:local \
  bash compose/keycloak/email-otp/verify/run-login-rehearsal.sh "$PWD/server/.venv/bin/python"
```

Use an absolute path to the Python interpreter because the script changes its working directory.

The rehearsal upgrades an initialized fixture realm twice and verifies that the second application performs zero writes. Admin login requires password, Email OTP and TOTP and produces a signed ACR 2 token. FDE login requires password and Email OTP and produces signed ACR 1. Both clients disable direct password grants. The tests also exercise invalid email codes, session attempt exhaustion, login recovery, organization tenant claims and a fixture FastAPI endpoint that rechecks PostgreSQL grants and tenant status.

The files under `verify/` are an integration fixture. Production realm rollout, API authorization wiring, profile-specific secret delivery and release publishing require follow-up integration. The existing-realm updater must run during a maintenance window because it binds the verified realm browser flow before changing client assurance requirements.
