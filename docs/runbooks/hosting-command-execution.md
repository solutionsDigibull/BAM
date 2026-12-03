# Owned hosting command boundary

`scripts/hosting/owned_command.py` is a Linux subprocess primitive for the future
boot adapter. It enables no CLI, service or activation. The caller supplies a trusted
absolute executable/argv, explicit absolute working directory and environment, monotonic work deadline,
later cleanup deadline within its total budget, and bounded combined output allowance.
Successful stdout/stderr are private caller data; never log them implicitly.

The runner creates a fresh session/process group, uses no shell or inherited stdin,
drains both pipes within the capture limit, and observes exit without reaping the
leader before signalling its owned group. Timeout, overflow, interruption and failure
produce fixed diagnostics. Cleanup verifies the unreaped direct child/group identity,
sends SIGTERM with a bounded grace period, escalates to SIGKILL and reaps its direct
child within the remaining cleanup budget. Failure to establish group disappearance
returns `cleanup_complete=False`; callers must retain uncertain ownership and refuse
readiness. Orphan zombies may delay group disappearance and cannot be reaped here.
`cleanup_complete` concerns only that owned group; `containment_verified` always
remains false. The caller must not install another child reaper or SIGCHLD auto-reaping
policy while this primitive owns the child. Missing child ownership refuses signalling.

This is cancellation, not a sandbox. Descendants that deliberately escape the process
group, Docker-daemon-created containers, provider RPC side effects and blocked kernel
tasks require separate identity-verified reconciliation/fencing. Killing a Docker
client does not prove its containers stopped. The concrete activation adapter must
retain activation/container identities and reconcile these even when this primitive
reports complete process-group cleanup. Release provenance, file access, rotation,
secret redaction and cold-boot readiness remain parent #1346 acceptance gates.
Spawn and kernel syscalls run in this process; an uninterruptible kernel operation
requires an outer supervisor/cgroup budget. The checked deadline is not such containment.

Synthetic tests cover success/nonzero, environment/stdin, timeout, output overflow,
descendants, interruption and explicit cleanup uncertainty. They are not real Compose,
systemd, credential delivery or end-to-end auth acceptance.
