# Shared CI: resource and performance benchmark (2026-12-04)

Tool: `ops/ci/benchmark.py`. Raw data: `docs/evidence/ci-2026-12-04/benchmark/` (`samples.csv`, `summary.json`, per-VM consoles, `run.log`,
`cubesandbox-canary-during-benchmark.txt`). The first run (the OOM kill) and a crashed run are in `failed-runs/`. Context: [acceptance report](ci-acceptance-report.md).

## Method

Host: 64 GiB RAM, 20 threads, NVMe behind LVM; BAM (29 containers), the CubeSandbox host VM and three development VMs **running throughout**.
Phases: 90 s baseline with no CI, then job VMs started through the production path (`ci-vmctl`, slice, user, egress filter) running a fixed
75 s workload (4 CPU burners, a 3 GiB memory touch, a 3 GiB `fsync` write and read, a Docker build with a 400 MB layer), then a 20 s cool-down.
Sampled every 2 s: host CPU busy, load, MemAvailable, swap, data-disk utilisation and throughput, the `sbam-ci.slice` cgroup (CPU cores, memory, OOM kills,
pids), and latency of the BAM API, Keycloak, the CubeSandbox gateway and a Postgres `pg_isready`. The run aborts itself if host available memory < 12 GiB, swap grows by
1 GiB, or BAM latency exceeds 1 s for three samples (none triggered). Caveats are in the last section.

## Results (p50 / p95 / max unless stated)

| | baseline (no CI) | 1 VM x 8 GiB / 4 vCPU | 2 VM x 4 GiB / 4 vCPU each |
|---|---|---|---|
| Host CPU busy | 13.8 / 28.0 / 37.9 % | 40.4 / 43.4 / 45.9 % | 63.2 / 68.8 / 77.3 % |
| Load average (1 min) | 2.5 / 3.1 / 3.3 | 3.6 / 4.1 / 4.1 | 5.2 / 8.2 / 8.5 |
| MemAvailable, minimum (baseline median 29,287 MiB) | 29,134 MiB | 21,606 MiB (7.5 GiB below baseline median) | 22,325 MiB (6.8 GiB below) |
| Swap used | 3,982 MiB | 3,982 MiB (no change) | 3,982 MiB (no change) |
| Data disk utilisation | 4.4 / 10.4 / 14.4 % | 5.8 / 32.2 / 76.6 % | 12.7 / 36.1 / 76.5 % |
| Disk write, peak | 6 MB/s | 912 MB/s (the 3 GiB `fsync` burst) | 580 MB/s |
| `sbam-ci.slice` CPU | 0 | 4.0 cores (saturates its 4 vCPUs) | 8.0 cores |
| `sbam-ci.slice` memory, peak | 0 | 7,629 MiB of 10,240 | 6,737 MiB of 10,240 |
| New OOM kills | 0 | 0 | 0 |
| BAM API latency | 2.2 / 6.4 / 11.5 ms | 1.9 / 2.8 / 3.1 ms | 2.4 / 2.8 / 2.9 ms |
| Keycloak latency | 0.9 / 2.5 / 2.5 ms | 0.8 / 0.9 / 1.3 ms | 0.8 / 0.9 / 1.1 ms |
| CubeSandbox gateway latency (process answers) | 0.6 / 1.8 / 1.9 ms | 0.5 / 0.6 / 1.2 ms | 0.5 / 0.7 / 0.7 ms |
| Postgres `pg_isready` (includes `docker exec`) | 80.5 / 83.7 / 88.7 ms | 69.7 / 77.7 / 78.9 ms | 74.6 / 81.7 / 84.9 ms |
| Real CubeSandbox canary (sandbox create + egress checks) | 4.9-5.2 s over six runs before and after | 5.1 s at 12:42 (inside the benchmark) | |
| VM boot until the job starts | | 11.3 s | 10.4 s and 10.3 s (started together) |
| Workload wall time | | 75 s | 75 s each (the workload is time-bound, so this is **not** a throughput comparison) |
| Unit-reported memory peak / CPU time per VM | | 7.4 GiB / 5 min 12 s | 3.2 GiB / 5 min 12 s each |
| Docker build (400 MB layer) / 3 GiB write / 3 GiB read | | 11.5 s / 2.5 s / 2.1 s | |

Service latencies under CI load are at or below baseline; the baseline's higher tail reflects ordinary background activity of the other tenants, not CI.
There was **no swap growth, no new OOM kill and no abort** in either measured configuration.

## The negative result that sets the limit: 2 x 8 GiB

First run (`failed-runs/benchmark-run1-*`): two 8 GiB VMs started together. Within 15 s the kernel OOM-killed **both**
(`Memory cgroup out of memory ... oom_memcg=/sbam.slice/sbam-ci.slice`; qemu anonymous resident 4,772,484 kB and 5,678,912 kB when killed; one VM alone peaks at 7.4 GiB). The cgroup ceiling did its
job: the host and every other service were unaffected, and the failure stayed inside CI. But the admission logic at the time would have let the second job in and
then lost both, so the controller now **refuses at startup** any configuration where `CI_MAX_JOBS x (CI_VM_MEM_MB + 256) > CI_SLICE_MEM_MAX_MB`
(unit-tested), and the VM units carry `OOMScoreAdjust=500` so the kernel picks CI first under any future host-wide pressure.

## Safe concurrency (from measurements)

| Configuration | Result | Status |
|---|---|---|
| 1 x 8 GiB / 4 vCPU (default, `CI_MAX_JOBS=1`) | slice peak 7,629 of 10,240 MiB, services flat | **measured safe, recommended default** |
| 2 x 4 GiB / 4 vCPU | both complete, slice peak 6,737 MiB, 8 cores busy, load <= 8.5 (< `CI_MAX_LOAD1` 14) | **measured safe for this synthetic workload**; adopt only after a real job's footprint is known |
| 2 x 8 GiB | both OOM-killed in 15 s | **measured unsafe; now refused by the controller** |
| 3 or more | not run | untested; refused by the memory rule (3 x 4,352 MiB > 10,240 MiB) |

The recommended default stays one 8 GiB job at a time because the workflows' `unit` job (Postgres service, uv, pnpm, 45 minutes) and Playwright are expected to need
more than 4 GiB. **That expectation is an assumption**: no real BAM job has run on this runner yet. Revisit after the first real runs: measure the unit-reported
memory peak of each job (`journalctl -u 'sbam-ci-vm-*' | grep 'memory peak'`) and size VMs and concurrency from that.

## Limits of this evidence

- One run per phase; run-to-run variance is unknown, so small differences (a millisecond of latency) must not be read as effects.
- BAM was idle apart from background activity: no user or pipeline load was applied to it, so "BAM unaffected" is shown for an idle BAM, not a busy one.
- The host was never CPU-saturated (peak 77 % busy), so the claim that CI's CPU/IO weight of 20 yields to BAM and the other VMs under contention rests on
  kernel cgroup semantics, **not on a measurement here**. Development-VM responsiveness was not measured.
- The gateway probe shows the process answers (401); real sandbox behaviour comes from the host's own canary (one sample inside the window).
- The synthetic workload is not a BAM job. Absolute durations of real jobs, their Docker layer sizes, and their disk use are unmeasured.

## What the numbers say about shared admission

Observed resident memory at the same time (`hostcap-report-example.json`): BAM containers 8,744 MiB, CubeSandbox host VM 6,957 MiB, development VMs 11,791 MiB, CI idle, with
29,039 MiB still available. A CI job added up to 7.5 GiB (host available memory fell by that much). Each runtime checks only instantaneous free memory today; see [ADR 0056](adr/0056-host-capacity-governance.md) for the
shared reservation budget that stops independent runtimes from overcommitting together.
