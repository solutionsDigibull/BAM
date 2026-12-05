# HostCap staged live integration and rollback plan (FOR SEPARATE APPROVAL; nothing below is done)

## State today
* Governor shipped in the release, used only by the CI controller (and it is disabled). CubeSandbox, hosted BAM and dev VMs have **no** adapter: nothing was changed in, throttled, paused, restarted or killed on any of them.
* Verified LOCAL: 33 governor + 58 controller unit tests (91 pass); non-preemptible/non-borrowable semantics: `reclaim`/`emergency` can only select `preemptible` runtimes (CI); dry-run unless `--execute` as root.
* Emergency metrics (exact): memory pressure = `/proc/pressure/memory` **some avg10** (`psi_memory_some_avg10`): CI admission hold at `psi_max` 10 (ci) / 25 (others, `capacity.example.json`); emergency/reclaim trigger at `psi_critical` 40 or a waiting production request older than `reclaim_after_s` 120 s; worst-case production wait about 120 s + ~10 s to stop CI.
* Interrupted CI jobs cannot be reported successful: the controller holds no write path to job results (its only POST is `generate-jitconfig`; grep of `ci_controller.py`), results come only from the runner inside the VM, and a VM that dies drops the runner connection, which GitHub records as a failed/cancelled job. Cleanup (VM, disk, runner registration, lease, ticket) is covered by acceptance gates `cancel`, `timeout`, crash reconcile and the unit tests; real-GitHub confirmation is part of the blocked canary.

## Stages
| # | Stage | Change to production runtimes | Gate | Rollback |
|---|---|---|---|---|
| S0 | Shadow accounting on the host: `hostcap.py shadow` read-only against `/etc/digibull/capacity.json` declarations for BAM, Cube guest (nested 4 vCPU/8 GB, `inner_mib`), dev VMs (observe only) | none | declared vs measured within tolerance for a week, no ledger writes | delete the file |
| S1 | Adapter worktrees (CubeSandbox: `admin-a8`; dev VM: `server` session): wrapper `hostcap acquire/release` around guest start/stop and sandbox admission, `--parent` child leases, `observe:true` (records, never refuses) | restart of NOTHING; adapters read only | isolated tests on a second server or rehearsal VM | remove wrapper |
| S2 | Reserved floors become enforced for NEW CI admissions only (already so); CI uses them | none | acceptance + stress rerun | revert capacity.json |
| S3 | Production adapters switch from `observe` to fail-closed for NEW admissions | start paths of the owners' services (owner-approved window) | owner sign-off | `observe:true` again |
| S4 | Optional emergency timer (`hostcap emergency --execute`, CI only) | none (acts on CI) | dry-run logs reviewed | disable timer |

Every stage needs the server owner's approval; none can be approved by another session.
