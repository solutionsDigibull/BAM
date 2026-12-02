# OpenBao runtime delivery

Status: client foundation only (#1345). Protected publication (#1348) and complete boot/rotation (#1346) must land and pass rehearsal before enabling a stack service. Keep the existing hosting NO-GO until full release acceptance.

## Bundle and operator prerequisites

Use KV-v2 at `secret/data/bam/<environment>/runtime` (dev, staging or prod). Store one document with these fields:

```text
schema_version: 1
environment: selected environment
secrets: exact approved filename-to-string inventory
settings: exact approved Compose-setting-to-string inventory
```

Both OTP key names, `otp_hmac_key` and `login_otp_hmac_key`, are required: distinct 32-byte hex values generated securely. Never paste keys or AppRole credentials into shell arguments, issue comments or logs. Inventory files contain names only. Image references, Compose/Docker controls and deployment paths do not belong in settings; release.env remains authoritative.

The AppRole policy needs read on that environment's runtime data path and update on `auth/token/revoke-self`. Configure a service token with a positive lifetime no longer than 300 seconds. The client rejects unbounded/long-lived tokens and fails if revocation fails. The publisher will load AppRole material from systemd's protected credential directory; the client accepts only an in-memory masked credential object.

The library binds to a literal loopback IP, rejects redirects and ignores proxy variables. HTTPS uses Python's normal certificate verification/trust configuration; do not disable verification. Plain loopback HTTP assumes a trusted host and should remain a deliberate local-rehearsal choice. Remote Vault endpoints are outside this boundary.

## Migration and verification

Provision the new coherent document and scoped reader policy without deleting the old lab documents. Verify schema/environment, inventories and token lifetime with synthetic data first. Migrate the boot consumer only after publication/controller wiring is available; there is no automatic fallback to independently read `/secrets` and `/env`.

Focused check from the checkout: `cd server && uv run pytest -q tests/unit/test_openbao_delivery.py`. It uses synthetic loopback servers and verifies zero redirected requests, policy rejection, immutable snapshots and revocation failures. No real vault credentials or mail are needed. Do not interpret this component check as complete Debian boot/rotation acceptance.

Diagnostics are fixed error codes. `vault_redirect` indicates an unexpected redirect; `vault_http_403` requires a policy/auth review; `invalid_token_ttl` requires the role lifetime to be corrected; `inventory_mismatch` requires the approved document/names to agree. Inspect server audit records privately; never print a raw response body or credential for troubleshooting.
