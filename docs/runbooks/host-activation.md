# Protected host activation and rotation

This is the source implementation for the #1346 controller, not evidence that a host
has been installed, enabled, recovered or accepted. The unit and scripts are committed
for review. Do not enable them on the existing test/deployed host as a verification shortcut.
They never initialise/unseal OpenBao, change external database/SMTP passwords, build/pull
images, remove volumes, or automatically retry a failed activation.

## Installed trust boundary

An operator-reviewed installation must place the complete `scripts/hosting/` Python
package and `activation-gate.sh` under root-owned, non-writable `/opt/sbam/hosting`.
Use the reviewed OpenBao 2.7.3 host prerequisite, `run-sbam.mount`, and the new
`compose/hosting/sbam-stack.service` source. A system-installed compatible Compose plugin
must work with an empty private Docker client configuration; a user's plugin/configuration
is not an approved production dependency. Runtime verification uses the local Unix socket.
Installing this source, preparing credentials and approving a release are separate actions.

The controller runs as root in exactly `/system.slice/sbam-stack.service`, verifies actual
cgroup v2 swap maximum/current are zero before reading credentials, disables core dumps,
and checks the host-visible bounded `noswap` tmpfs through both mount namespaces. The
unit grants the limited capabilities needed for changing file owners, reading protected
process metadata and running cleared-group denial checks. Access to the Docker socket is
itself privileged. No claim that process groups contain daemon work is made.

Encrypted systemd credential names are `openbao-role-id` and `openbao-secret-id`, sourced
from `/etc/credstore.encrypted/sbam-openbao-{role,secret}-id`. These files and their custody
are operator prerequisites, never checked into Git. No root token, recovery share or
unseal key is part of the runtime role. Missing prerequisites refuse startup.

## Approved release recipe

`/etc/sbam/activation.json` is a protected, duplicate-key-free JSON object with exactly:

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer `1`, never a Boolean |
| `release`, `environment`, `project` | Approved release identifier, dev/staging/prod, dedicated Compose project |
| `profiles`, `available_profiles` | Selected extra and available profile lists; `core` is implicit, not a list entry |
| `files` | Relative release filenames to SHA-256, including `release.env`, every selected Compose file and `deployment-receipt.json` |
| `service_images` | Every selected service to an approved digest-qualified image |
| `starts` | Every selected service's `kind` job/daemon, complete absolute command argv, positive numeric `uid`/`gid`, dependency conditions, `ingress` Boolean and daemon-only absolute `readiness` argv |
| `isolation` | Every selected service's independently approved complete `mounts`, effective `network_mode`, and `readonly_root` Boolean |
| `bindings` | Every reader's in-container secret target to individual generation filename |
| `secret_names`, `setting_names` | Exact approved bundle inventories |

Each isolation mount specifies `kind`, `source`, `target`, `readonly` and applicable
`propagation`. `@GEN@/filename` is the only generation substitution. Do not list the two
controller gate mounts: the controller adds them itself. Do not derive expected mounts,
commands or images from running containers. The deployment receipt must bind the canonical
JSON SHA-256 of the object containing `service_images`, `starts`, `isolation`, `bindings`
as `activation_recipe_sha256`. Root file ownership alone does not substitute for review
and independent release approval.

The complete original entrypoint plus command must be supplied as argv, not a shell
string or image default. All selected images need `/bin/sh` for the explicit gate; all
selected services must support non-root operation. Readiness commands must be reviewed,
read-only, repeatable, and wait for readiness within the enclosing deadline. No automatic
Docker exec retry occurs. The controller suppresses image/Compose health checks until
release and invokes only the approved explicit readiness command afterward. An image
without these prerequisites is refused; it is not silently excluded.

## One activation transaction

1. Hold the publisher activation lock throughout the transaction. Invalidate readiness.
   Refuse another attempt when persisted daemon/gate cleanup is uncertain or a previous
   attempt lacks a committed outcome.
2. Verify the host OpenBao gate and every release file hash, approved release/profile
   receipt and recipe binding.
3. Fetch one coherent runtime bundle in a private bounded child, revoke its token before
   receiving the bundle, and stage a fresh immutable generation. Resolved settings and
   secret values remain private; they are never receipt/log fields.
4. Resolve Compose twice and validate the approved images and existing reader policy.
   Add an immutable gated overlay. Resolve it again before any daemon mutation and check
   the entire selected model against the separately approved isolation inventory. Reject
   alternate hooks, configs, delegated providers, devices, namespace sharing, extra mounts or capabilities. Existing named volumes must prove local/no-option/project ownership before any create; external volumes are refused.
5. Persist the attempt before stopping previous exact receipt-owned IDs. Stop ingress
   first. Refuse foreign/manual project inventory, rather than adopting or deleting it.
6. Create every container once without build/pull. Start each in dependency order behind
   its FIFO gate. Verify its exact container/image/labels, complete mounts, named-volume
   backing, kernel security, reader cgroup and open-only file permissions while held.
   Disable automatic restart. Persist the held proof before releasing the command once.
7. Capture successful one-shot terminal state with the same container start identity and
   metadata. Start dependent daemons only after that evidence. Run approved readiness
   checks and repeat security/PID-start checks. Start ingress last.
8. Reconcile the whole inventory. Persist ownership, verified readiness, then the committed
   attempt. `active.json` with `state=OWNED` is ownership only, not a success indication.
   A missing committed attempt or nonzero controller result makes partial publication
   unusable. The FSM also checks the total deadline after releasing the lock.

Every external controller command is also bracketed by a bounded census of the dedicated nondelegated unit: only the controller PID and no nested cgroup are admitted. Unknown members are never signalled by this census. Uncertain owned-group or descriptor cleanup stays sticky, refuses READY and is persisted to block restart; failed-stop uncertainty has its own reconciliation marker. This is scoped observation, not universal descendant containment or Docker daemon cancellation proof. The actual loaded-unit restrictions and outer termination still require server acceptance.

The total attempt budget is 600 seconds including a 30-second reserved cleanup budget;
the outer unit allows bounded termination of controller children. Client cancellation
cannot cancel Docker daemon work. Such uncertainty is retained even after an empty scan.
Failures invalidate readiness, preserve generations/volumes and record fixed diagnostics.
The next attempt is blocked pending reconciliation; there is no blind retry or credential
rollback. Generations and gate directories are not automatically pruned.

## Stop, recovery and remaining acceptance

`ExecStop` uses only a committed protected ownership receipt, verifies the whole inventory
and exact labels again before each stop, stops ingress first, and verifies every owned
container stopped. It uses the previous receipt even if the next release policy changed.
A changed/missing/uncertain inventory refuses automatic stopping and needs operator
reconciliation. No project-wide down, container removal or volume deletion is used.

An uncertain attempt requires an operator to fence late daemon operations and verify exact
owned process/container liveness before retiring its attempt metadata. Do not delete a
failure record or generation merely to get past a refusal. Release/profile changes that
remove previous service names require explicit inventory migration; this adapter does not
adopt or remove those services. The externally retained recovery generation/high-water,
recovery-share custody, connection-key compatibility and stale-copy effect fencing remain
separate system recovery gates. This controller does not implement snapshot rollback or
release SMTP/Temporal work after a restore.

Local evidence includes synthetic Docker/proc/fault tests, real unprivileged FIFO/shell
barrier tests, and config-only checks with Compose 5.5.1. It does not include actual root
systemd installation, real credential loading, protected tmpfs bind access, application
migration execution, daemon health, cold boot, credential rotation, power loss, restore,
or a certifying CubeSandbox pipeline. Full local `make check` has not been run for this
milestone. Global go-live stays unaccepted until the following disposable server tests pass:

- Boot sealed/unavailable/wrong-version OpenBao, missing/wrong credentials, invalid receipt,
  file/image/config drift, incomplete mounts and nonzero swap; prove no consumer command
  or ingress starts on refusal and no credential material appears in logs.
- Boot a complete approved release, capture held kernel/file-access evidence for every
  reader and migration job, prove denied unrelated-user access, migration-before-consumer
  ordering and ingress last. Compare actual complete inventory with the receipt.
- Rotate an explicitly approved coherent bundle. Prove old consumers stop, replacements
  use the new generation, tokens are revoked and old generations remain available for
  ownership reconciliation, never credential rollback.
- Interrupt create/start/exec/publication, kill the controller and reboot. Prove readiness
  is absent, uncertainty survives where required, late daemon work is fenced and recovery
  cannot start a second overlapping attempt. Exercise stop with a changed next policy.
- Perform isolated DB/Vault/embedded-store restore with external recovery high-water,
  old-copy fencing, held Temporal/SMTP effects and distinct OTP/JWT/connection-key
  compatibility. Successful source tests are not this recovery evidence.

### Retained first-fault barrier

The controller now retains `/var/lib/sbam-hosting/reconciliation-required.json` before replacing its latest
`failure.json` diagnostic. It preserves the original nonsecret failure record and complete
attempt receipt, including any known generation/container binding. Existing uncertain
failure records are retained in that barrier before later refusals overwrite diagnostics.
Daemon, controller-child, gate-cleanup, cleanup-error and publication uncertainty all
require reconciliation; a later clean refusal cannot erase them. Both invalidation and
READY publication refuse a retained barrier, including in the same activation instance.

There is no automatic barrier-clear or recovery command in this change. Repeated retries,
elapsed time, an empty container scan or a new activation ID do not reconcile old effects.
A separately reviewed operator procedure must establish exact host/daemon fencing, custody,
generations and provider/SMTP/Temporal/database outcomes before any future retirement
mechanism is enabled. Preserve the record; never remove it just to make activation pass.
This source/unit change is not cold-boot, loaded-unit, actual daemon cleanup or restore proof.
