# OpenBao runtime delivery

Status: client foundation (#1345) and protected publication (#1348). Complete boot/rotation (#1346) must land and pass rehearsal before enabling a stack service. Keep the existing hosting NO-GO until full release acceptance.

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

## Protected staging component

This is a Linux host component, not a command to run inside an application container. Install `sbam-sync-secrets.py` and `openbao_runtime.py` together in a root-owned directory that other users cannot modify. The command requires root. It does not start Docker or create a readiness marker.

The supplied `compose/hosting/run-sbam.mount` defines `/run/sbam` as a root:root 0700, bounded 16MiB tmpfs with noswap/nodev/nosuid/noexec. Unsupported `noswap` must fail; never remove that protection to bypass an error. Staging compares the process and host PID 1 mount tables, device identity and actual capacity. A mount visible only in a private service namespace fails preflight. Full controller acceptance must also prove Docker consumers see the files.

Before installation, from the repository root, check the unit without enabling it:

```sh
systemd-analyze verify compose/hosting/run-sbam.mount
cd server
uv run pytest -q tests/unit/test_openbao_delivery.py tests/unit/test_openbao_publication.py
```

Do not enable this mount or an incomplete stack unit as part of the component check. The complete installation sequence belongs to #1346. It must supply root-owned inventory files `/etc/sbam/secret-inventory` and `/etc/sbam/compose-setting-inventory`, each containing approved names separated by whitespace. They may be 0644 but must not be group/other writable. The service's `CREDENTIALS_DIRECTORY` must contain root-owned regular files `openbao-role-id` and `openbao-secret-id`, readable only by root. Encrypted systemd bootstrap delivery is wired with the controller; never pass credential values as arguments. The loader opens each final path without following symlinks, checks and reads the same descriptor, and bounds input to 64KiB.

When that controller is available, the staging interface is `python3 /opt/sbam/hosting/sbam-sync-secrets.py --environment staging --address https://127.0.0.1:8200` with trusted certificate configuration and service-provided credentials. This is an interface example, not a complete startup command. TLS policy and a deadline for the entire operation are activation prerequisites; a socket timeout alone is not that deadline.

The command sets umask `0o077` itself, so the caller's umask cannot make its lock file unusable. Failures print one fixed code on stderr and exit 1 (`credentials_directory_missing` when `CREDENTIALS_DIRECTORY` is unset). An unexpected error prints `publication_unavailable (<ExceptionClassName>)`, never its message. On success stdout is one JSON object with `state`, `version`, `generation` and `settings`.

After successful validation and token revocation, staging reports `STAGED`, the KV version, an immutable generation path and that generation's `.compose.env` path. Secret files are root:41000 mode 0440; settings are root:root 0400; each generation directory is 0700. Mount only declared individual secret files into consumers, never the full directory. Group membership alone cannot traverse the host's protected directories.

The shared `.activation.lock` rejects competing preparation. The controller must hold this same lock across fetch/staging, model validation, recreation and readiness, using the internal staging functions; invoking the standalone staging CLI and releasing its lock is not full activation. Bind both settings and secret files to the returned generation path. `current` is only a managed publication pointer, never an activation input. A later staging operation must not change an already selected generation.

An error before publication retains the prior pointer. A post-rename or uncertain publication error conservatively retains the possible live generation. Prior generations are not removed by this component: automatic cleanup waits until #1346 proves consumers were recreated and recovery files are no longer needed. The bounded filesystem fails closed when full. Do not manually delete a generation used by any consumer.

File-backed noswap does not cover copies in process memory. The controller must apply and verify process/consumer swap limits, including actual cgroup-v2 `memory.swap.max=0`, and preserve release image pins. These component tests do not establish full Debian boot, rotation, rollback or release acceptance.

## Pure boot policy contract (#1382)

`boot_policy.py` validates trusted release metadata and resolved Compose models without starting services. The caller must establish root-owned file provenance, select the deployment receipt for that release/environment, and resolve the release manifest before constructing the baseline. Bootstrap requires an explicit approved-bootstrap receipt; failed deployment records are rejected. Supplemental profile files follow the deployment script order, with the environment overlay last.

The final model must preserve selected services, images and declared consumer mounts. Secret readers require individually pinned generation files, the reader group, bounded memory and an equal total memory/swap ceiling from the final selected profile budget. Compose `configs` mounts are unsupported for every selected service, including nonreaders, because they offer another file-delivery route. Host namespace sharing, privileged readers, lifecycle hooks (`pre_start`, `post_start`, `pre_stop`), device cgroup rules, dangerous binds and external/custom-driver volumes are rejected for secret readers. Diagnostics contain fixed codes only. This policy validates normalized Compose JSON, not raw YAML.

Run `cd server && uv run pytest -q tests/unit/test_hosting_boot_policy.py` for synthetic policy checks. These checks do not prove file provenance, Docker cgroup enforcement, network isolation, readiness, or recovery. The #1346 controller must establish those boundaries and hold the activation lock through staging, validation, recreation and readiness before any service is enabled.

## Activation transaction contract (#1387)

`boot_controller.py` coordinates trusted adapters under the publication lock: invalidate readiness, preflight the release, stage one immutable generation, validate the pinned model, quiesce/recreate owned consumers, verify them, then publish readiness. Its immutable outcome contains release/consumer metadata and fixed codes, never bundle values. A staged generation is retained in the outcome even when a later policy/deadline check fails. Failed or uncertain staging retains a recovery-required signal; no generation or data volume is deleted and no credential rollback is attempted.

The total monotonic time budget reserves a cleanup portion. Failed activation attempts invalidate readiness, stop the attempted owned consumer set and record redacted recovery evidence while the lock is held. A cleanup failure or uncertain lock release returns `CLEANUP_REQUIRED`; a receipt write that may have succeeded is never reported as READY after an error. These checks cannot interrupt a hung adapter: each concrete operation must enforce/cancel at the passed absolute deadline. The runtime adapter and systemd timeout remain mandatory before installation.

This component has no CLI or concrete Docker, Vault or systemd adapter and does not enable a stack. Supported OpenBao service/bootstrap/unseal instructions, host file provenance, real consumer/cgroup checks, bounded runtime cancellation, retention reconciliation and Debian13 boot/recovery rehearsal remain #1346 prerequisites. Test the contract with `cd server && uv run pytest -q tests/unit/test_hosting_boot_controller.py`.
