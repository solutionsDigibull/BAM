# Actual reader isolation metadata

`runtime_isolation.verify_isolation` compares a trusted immutable `IsolationPlan`
with an actual Docker inspect subset. It performs no I/O, starts no container and
reads no secret. Fixed diagnostic codes never contain raw metadata.

The caller must construct the **complete** approved mount inventory from protected
resolved configuration plus independently verified Docker volume identities. A
volume name is not proof of its backing storage or driver options. Bind source
provenance, read-only file ownership and private tmpfs generation delivery are
separate checks. Never construct the expected plan from the actual record being
verified, or count subset equality as complete inventory equality.

This boundary requires capability drop ALL, no added capabilities/devices/device
rules/volumes-from, no-new-privileges, isolated PID/IPC/UTS/cgroup namespaces and an
exact approved Docker network mode. It supports only the daemon defaults encoded
in this contract; unsupported shapes fail closed. A named Docker network must have
its ownership and topology verified separately. Default user-namespace mode does
not prove user remapping. Root filesystem writability must match explicit policy.

Mount comparison includes type, exact bind path or approved local-volume name,
target, RW and bind propagation. Extra, duplicate or missing targets fail. Parent
secret-directory mounts and unsafe host binds cannot be approved by this contract.
Individual secret files must come from a pinned `/run/sbam/vN-<32hex>/name` and be
read-only under `/run/secrets`. Only rprivate bind propagation is supported.

This pure gate is not actual effective-process capability verification, network
isolation, image/PID identity, cgroup no-swap proof, file-access proof, lifecycle
hook verification or health/readiness. The concrete adapter must collect the right
metadata from the owned local container, recheck identity across all gates and
reconcile every selected service and one-shot job before publishing readiness.
Parent1346 boot/rotation/recovery acceptance remains incomplete. The1402 checker
provides a different limited image/process/kernel check and does not imply these
additional fields passed. This module has no activation CLI or enabled service.
