# ADR 0056: One dynamic resource pool for BAM, developer VMs, CubeSandbox and CI

- Status: Accepted
- Date: 2026-12-04

Detail: accepted for implementation, 2026-12-04 (user approved the architecture with adjustments). Implemented: `ops/capacity/hostcap.py` v3 (governor, tests),
CI controller integration (profiles, persistent queue tickets, PSI hold, release on finish), per-VM cgroup caps in `ci-vmctl`. NOT implemented here (owners of the other
runtimes decide): CubeSandbox and developer-VM start paths calling the governor, BAM reporting. Evidence: `docs/evidence/ci-2026-12-04/` (`profiles/`, `benchmark/`,
`failed-runs/`); findings: `docs/ci-profiling-findings.md`.

## Context

Four runtimes share one 64 GiB / 20-thread host and each used to decide alone whether it may start work: BAM (29 containers, no aggregate limit), CubeSandbox (one 8 GiB
guest with its own scheduler and per-principal quotas, sandboxes nested inside the guest), developer VMs (three 6 GiB guests started by hand, lazily resident), and CI job VMs
(ephemeral KVM guests under `sbam-ci.slice`). Measured 2026-12-04: ~31 GiB used, 3-5 GiB swap in use, BAM 8.7 GiB, Cube VM 7.0 GiB, dev VMs 11.8 GiB resident (18 GiB promised).
Two 8 GiB CI jobs under a 10 GiB slice were both OOM-killed within 15 s; the slice protected the host but nothing refused the second job. Another session's disk copy moved host
swap by 1.6 GiB during a CI benchmark: tenants affect each other through RAM, swap and IO, so isolation by static partitions alone neither protects nor shares well.

## Decision

1. **One pool, guaranteed floors, no permanent partitions.** Pool = physical RAM - host reserve. Each runtime declares a *floor* (memory nobody else may take), an optional
   *ceiling*, a *weight* (fair share in the queue) and a *priority* (pressure/sacrifice order; not queue order). Everything above the floors is shared. A floor is only
   justified by a measurement (`hostcap.py report` shows observed use; the example config records why each number was chosen) and is **borrowable** where reclaiming it is safe:
   the unused part of a borrowable floor (above `max(reserved, observed x 1.25)`) can be lent to others. Lending is safe because (a) every lease carries a ttl estimate, (b) the
   owner's own request goes through the same queue and its earliest start is protected by the backfill rule, and (c) nothing is ever revoked by killing: an owner that wants its
   floor back waits for loans to end. Runtimes that grow without asking (BAM containers) keep the whole floor protected until a cheap observation point exists.
2. **Atomic reservation leases.** `acquire` checks and writes the lease under one flock: runtime ceiling, `max_concurrent`, pool, the protected floors of every other runtime, CPU
   threads, required node capabilities, and memory pressure (PSI `some avg10`). A lease holds the *guest size* (a QEMU guest allocates lazily, so sampling free memory at admission
   lets runtimes overcommit together) and is alive while its systemd unit or pid exists, plus 60 s grace; dead leases and the children of a dead parent are reaped on every call.
3. **Weighted fair queueing with conservative backfill, aging and starvation prevention.** A request that cannot start becomes a ticket (persisting across calls for a polling
   controller, owned by a pid for a blocking caller, withdrawn by `cancel`, dropped when stale). Order: virtual finish time (start + size / weight) minus an aging credit. The head
   goes first. A later request may backfill only if it fits now and the earliest start of **every earlier waiting request**, simulated from lease expiry estimates, does not move
   later; a request that has waited longer than `starve_s` blocks all backfill. A request that fits but is itself held back blocks nobody. Temporary exhaustion therefore queues.
4. **Nested guests are accounted once.** A lease with `--parent` consumes the parent's `inner_mib` (e.g. CubeSandbox's 8 GiB guest = lease `cube-guest`, inner 7168 MiB; each sandbox
   is a child lease of 1 GiB). Children never add to the host pool, can never exceed the parent's inner capacity, and vanish with the parent.
5. **Admission is the protection; kernel limits are the backstop; OOM is the last resort.** CI VMs carry `MemoryMax = guest + 512 MiB`, `MemorySwapMax=0`, `CPUQuota`, `TasksMax`,
   `OOMScoreAdjust=500` and run in `sbam-ci.slice` (CPUWeight 20, MemoryMax = the CI ceiling). The controller also holds all new jobs on host memory/disk/load floors and on memory or IO
   PSI. The queue is GitHub's for CI (jobs stay `queued` there while held) and CubeSandbox's own for sandboxes; both call the same governor, so there is no second scheduler.
6. **Supplemental memory features are not capacity.** Optional balloon with free-page reporting (`CI_VM_BALLOON=1`, off by default): measured to return a freed 3 GiB to the host in
   ~20 s; reservations stay the guest size. Guest zram overcommit is rejected (it survived a compressible spike, was OOM-killed by incompressible data). CI never swaps (`MemorySwapMax=0`).
7. **Nodes.** Per-node config and ledger. `hostcap detect` reports RAM, threads, cgroup v2, PSI, kvm, nested virtualization, io scheduler; `init` writes a starting config scaled to the
   hardware; `--require kvm,nested-virt` makes placement capability-aware (exit 4 = this node cannot, so a multi-node controller tries another). No cluster scheduler: jobs go to
   whichever node's controller admits first.
8. **Security boundaries are untouched by sharing.** The governor stores sizes, ids and liveness handles only (no secrets, no tokens, no template or evidence data); the ledger directory
   is 0775 `root:sbam-ci-ctl`; resource sharing never merges identities: CI VMs keep their own user, egress filter and no access to BAM, Postgres, OpenBao or Keycloak; the developer-local
   BAM remote-sandbox integration, CubeSandbox principals/templates and evidence ownership stay with their owners and are not read or changed by `hostcap`.

## Ownership and coordination

All ten commits under `ops/cubesandbox/` on `cubesandbox-local-host` are authored by `prateek <prateek.h@digibull.ai>`; the infrastructure closeout (`infra/shared-infra-portability`,
ADR 0052-0054, runbooks, host timers) records no other owner and no handoff document names a CubeSandbox scheduler owner. The owner is therefore *identified by authorship, not
confirmed*; this change makes no edit to CubeSandbox, the gateway, the dev VMs or BAM. The integration points they would adopt are `hostcap.py acquire|run|release` (guest and
nested sandbox leases).

## Alternatives rejected

Permanent per-runtime budgets (they strand RAM and were the original design; kept only as a v2 read-compatibility mode); a central daemon that starts every VM (couples four systems
to one failure domain); Kubernetes/Nomad (replaces rather than governs the runtimes); kernel limits only (turns every excess into an OOM kill of running work); guest zram or swap as
capacity (shown unreliable); `memory.high` and `IOWeight` as the primary guard (see `docs/ci-profiling-findings.md`: IOWeight is a no-op on this NVMe, results of `memory.high`/`io.max` below).

## Consequences

- The governor is advisory until each runtime calls it; the example floors are documented estimates that must be re-measured after a week of `report` output.
- A lent floor delays its owner only by the remaining ttl of the loans; if ttl estimates are wrong the owner waits longer, never fails.
- Starting a developer VM or a Cube guest through `hostcap run` is the one change the other owners must make for the pool to be honest.

## Amendment 2026-12-05: review findings, reclaim policy, owners

Independent review of v3 found and fixed (tests in `server/tests/unit/test_hostcap.py`, gates in `ops/ci/acceptance.sh`):
- **Corrupt or unreadable ledger used to read as "empty"**, which would have granted capacity that is already promised. Now every operation fails closed (exit 5, reason first on stdout); `hostcap.py repair` moves the files aside.
- **A wedged lock holder could block callers forever**: the lock now times out after 10 s (fail closed).
- **PID reuse** could keep a dead lease alive: pids are stored with their kernel start time and compared.
- **Promises were unbounded**: a lease's ttl is clipped to the runtime's `max_lease_s` (CI: 3,600 s, equal to its enforced `RuntimeMaxSec`), so the time others can wait for a loan is bounded by something the kernel enforces.
- **No way for production to stop waiting**: `hostcap.py reclaim` (planner) and `emergency` (policy; dry run unless `--execute`, root only) may stop *preemptible* batch leases (lowest priority, newest first) when a non-preemptible request has waited longer than `reclaim_after_s` (120 s) or memory pressure exceeds `psi_critical` (40 %). Worst-case wait for production = `reclaim_after_s` + stop time (about 10 s for a job VM). Preemption fails the CI job; GitHub keeps the job and it is re-run. `cubesandbox`, `bam` and `devvm` are never preemptible. The policy ships as a command, not as an enabled timer: enabling it is part of the runtime owners' adoption.
- **Shadow accounting** (`hostcap.py shadow [--strict]`): declared vs observed per runtime, read-only: the first adoption step for any live runtime.
- Controller: a job's runner size now comes from the profile label the job requests (see ADR 0055 amendment), each launch takes a persistent fair-queue ticket (`gh<job id>`), withdrawn when GitHub drops the job.

Ownership (confirmed from live sessions on 2026-12-05, not from commit authorship): CubeSandbox host and hosted BAM: the workstream on `~/BAM` branch `cubesandbox-local-host` (session `admin-a8`); the developer VM (Instant Shell) workstream (session `server`) owns neither and runs guest-level checks only; `admin-08` wrote only the early host ensure script. All three said accounting must be read-only/shadow, that the CubeSandbox guest is one nested 4 vCPU / 8 GB block whose 8 sandboxes are never counted again, that no session may throttle, pause or kill the guest, gateway, evidence service, sandboxes or dev-VM QEMU, and that a cutover needs the server owner's explicit approval, which none of them can give. See [the integration contract](../capacity-integration-contract.md).
