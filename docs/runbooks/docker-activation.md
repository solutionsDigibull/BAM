# Owned Docker activation integration

This internal actuator supplies the concrete bounded Docker transport and lifecycle
operations for the hosting activation transaction. It exposes no command-line entrypoint,
enables no service and writes no readiness receipt. Its inputs must come from protected
release/consumer planning while the shared activation lock is held.

`LocalDocker` uses the local Unix socket, explicit private client configuration and
bounded owned-command execution. Inspect templates omit environments, commands and
health-log bodies; only identity, health status, approved security fields and mounts are
captured. No image pull, build, volume deletion or project-wide down is performed.

Quiescing requires exact container IDs from a trusted previous activation receipt. The
complete observed project inventory must match it, and each ID is reinspected before
stopping. Unknown/adopted/manual containers fail closed. Stop does not override configured
service grace periods; the outer deadline still bounds the client operation. Failed
quiescing prevents creation.

Recreation is one attempt per actuator instance, with exact release file/profile order,
project, immutable generation settings/overlay and image environment pins. It forces
recreation with no build/pull. Every selected service must appear exactly once with the
expected image and activation/generation labels. The protected overlay must include those
labels before this method is called; the actuator does not infer ownership from an image
name or a current observation alone.

Verification calls the required concrete verifier for every service and rechecks the
whole inventory and stable identity afterward. Health may advance from starting to healthy;
running services must be healthy at the final check. A supplied test double is not actual
kernel, file-access, isolation or job evidence. The production verifier must combine
`runtime_isolation`, `consumer_runtime`, independently approved nonsecret mounts and volume
provenance, actual process capabilities, granted/denied file access and lifecycle-specific
readiness. Completed one-shot jobs need captured execution evidence; an exit0 alone does
not prove their cgroup/file access. No production verifier or enabled host controller is
provided by this actuator.

On failure, cleanup stops only IDs with the exact current activation/project/service and
generation binding. Foreign activations are not stopped; foreign or live previous inventory
requires reconciliation. If Compose creation failed, even a successful stop/empty scan
does not prove no daemon work remains: `activation_daemon_uncertain` is retained. The outer
FSM must invalidate readiness, retain staged/live generations and require recovery; never
release an uncertain generation or advertise READY. No credential rollback occurs.

Synthetic tests exercise ownership, force-recreation arguments, image/label/inventory
faults, prior-receipt admission, runtime-verifier failure and late-daemon uncertainty.
They do not start Docker containers. Full boot/secret rotation/recovery remains #1346
acceptance and must be rehearsed in an explicitly disposable environment.

## Running-process verifier

`activation_verifier.RunningVerifier` is the concrete running-service verifier. Supply
the independently approved complete `IsolationPlan` inventory and exact reader bindings;
never build either from the observation being verified. It combines actual container
and image identity, whole mount/security metadata, named-volume project/driver/backing
checks, existing cgroup/reader checks and effective kernel process security fields.
Capabilities must be zero, no-new-privileges enabled and seccomp filtering active.

Authorized reader probes open only a descriptor as the observed non-root uid/gid inside
the container. A separate cleared-group nobody probe must fail to open the protected
host path. Neither probe reads or prints secret bytes. Missing shell/id/setpriv support
refuses verification, rather than becoming a passing denial. PID start identity and
security metadata are checked again after probes. External process/kernel reads still
need the outer supervisor's total deadline and host trust.

Completed one-shot services are deliberately refused by this verifier. Before enabling
the full host controller, provide captured pre-execution cgroup/file-access evidence and
terminal evidence for selected migration/init jobs. Do not remove them from the inventory
or treat exit0 as equivalent proof. Protected bootstrap/release inputs, bounded fetch and
publication, activation overlay persistence/labels, readiness receipts, retention and the
systemd entrypoint remain controller integration gates; this local code enables none.

## Concrete gated host integration

The local `host_activation.py` wiring and `sbam-stack.service` source now connect these
components; see [Protected host activation](host-activation.md) for the exact recipe,
trust boundary and unperformed server acceptance. The ungated `DockerActivation.recreate`
API remains an internal transport; the host entrypoint uses `GatedActivation` instead.

The host driver creates containers without running application entrypoints, suppresses
image health checks, starts the controlled non-root shell barrier, persists the held
security proof and releases each command once. Daemons require explicit approved readiness
argv; completed jobs require captured terminal state with matching container start identity.
A service that cannot meet the shell/user/command/health requirements is refused. No
production compatibility or actual host acceptance is inferred from the synthetic tests.
