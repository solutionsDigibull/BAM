# HostCap staged live integration and rollback plan (FOR SEPARATE APPROVAL; nothing below is done)

## State today
* Governor shipped in the release, used only by the CI controller (and it is disabled). CubeSandbox, hosted BAM and dev VMs have **no** adapter: nothing was changed in, throttled, paused, restarted or killed on any of them.
* Verified LOCAL: 33 governor + 58 controller unit tests (91 pass); non-preemptible/non-borrowable semantics: `reclaim`/`emergency` can only select `preemptible` runtimes (CI); dry-run unless `--execute` as root.
* Emergency metrics (exact): memory pressure = `/proc/pressure/memory` **some avg10** (`psi_memory_some_avg10`): CI admission hold at `psi_max` 10 (ci) / 25 (others, `capacity.example.json`); emergency/reclaim trigger at `psi_critical` 40 or a waiting production request older than `reclaim_after_s` 120 s; worst-case production wait about 120 s + ~10 s to stop CI.
* Interrupted CI jobs cannot be reported successful: the controller holds no write path to job results (its only POST is `generate-jitconfig`; grep of `ci_controller.py`), results come only from the runner inside the VM, and a VM that dies drops the runner connection, which GitHub records as a failed/cancelled job. Cleanup (VM, disk, runner registration, lease, ticket) is covered by acceptance gates `cancel`, `timeout`, crash reconcile and the unit tests; real-GitHub confirmation is part of the blocked canary.

## Update 2026-12-05
* **S0 is running (read-only):** transient unit `hostcap-shadow` (`ops/capacity/shadowwatch.sh`, 7-day cap, nice 19, root-owned snapshot in `/srv/data/ci/shadow/`) logs declared-vs-observed memory per runtime every 5 min to `/srv/data/ci/logs/hostcap-shadow.jsonl`. Declarations: `ops/capacity/capacity.shadow.json` (BAM static 9,900, Cube 9,216 with inner 7,168, dev VMs 11,800 borrowable, CI ceiling 10,240, host reserve 8,192; floors total 32.5 GiB, leaving about 21.8 GiB shared headroom of 62.5). First reading: all four runtimes `ok` (BAM 7.9 GiB, Cube 6.8, dev VMs 9.8 GiB, CI idle). Gate: a week of samples with no `UNDER-DECLARED`; stop with `sudo systemctl stop hostcap-shadow`.
* **Observe-only adapter mode (`acquire|run --observe`)** for stage S1: records the lease so CI admission sees the memory, never refuses, queues or delays, and a broken ledger never blocks the workload (fail open for observers, fail closed for CI). Unit-tested (nested guest accounting, crash reaping, CI sees observed leases).
* **Read-only commands** (`shadow`, `report`, `leases`, `queue`, `fits`) no longer create or write the ledger and work when it does not exist; mutating commands fail closed with one line.
* **Peers:** CubeSandbox/hosted-BAM session confirms the Cube numbers (8 GiB guest + about 1 GiB overhead; 8 sandboxes, 4 reserved for BAM), has not checked BAM's figure, and will not adopt any adapter without the server owner. The dev-VM session was asked the same. No adapter exists in any production runtime.
* **Update later 2026-12-05 (owner approvals):** the ledger directory is LIVE and managed (tmpfiles + group `digibull-capacity` + boot-time init and self-healing timer; contract doc, handover section 9); the ledger fails closed for CI when missing, uninitialised, from another boot, corrupt or incomplete; S1 observe-only adapter development and isolated testing is approved for CubeSandbox, hosted BAM and the dev VMs (each owner builds its own; live attach only in an approved window, nothing restarted). Developer-VM memory now reads above its declaration (14.8 GiB observed vs 11.8 declared): the declaration is to be corrected by its owner, S0 continues.
* Pending decisions for the server owner: who wires the S1 adapters and in which window; (decided: the installer creates and manages the ledger directory; governed CI admission `CI_CAPACITY_CMD` remains stage S2).

## Stages
| # | Stage | Change to production runtimes | Gate | Rollback |
|---|---|---|---|---|
| S0 | Shadow accounting on the host: `hostcap.py shadow` read-only against `/etc/digibull/capacity.json` declarations for BAM, Cube guest (nested 4 vCPU/8 GB, `inner_mib`), dev VMs (observe only) | none | declared vs measured within tolerance for a week, no ledger writes | delete the file |
| S1 | Adapter worktrees (CubeSandbox: `admin-a8`; dev VM: `server` session): wrapper `hostcap acquire/release` around guest start/stop and sandbox admission, `--parent` child leases, `observe:true` (records, never refuses) | restart of NOTHING; adapters read only | isolated tests on a second server or rehearsal VM | remove wrapper |
| S2 | Reserved floors become enforced for NEW CI admissions only (already so); CI uses them | none | acceptance + stress rerun | revert capacity.json |
| S3 | Production adapters switch from `observe` to fail-closed for NEW admissions | start paths of the owners' services (owner-approved window) | owner sign-off | `observe:true` again |
| S4 | Optional emergency timer (`hostcap emergency --execute`, CI only) | none (acts on CI) | dry-run logs reviewed | disable timer |

Every stage needs the server owner's approval; none can be approved by another session.
