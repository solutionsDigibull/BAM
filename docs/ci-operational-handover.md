# Shared CI: operational handover (2026-12-05)

One page of "what is where". Detail lives in the linked documents. Evidence is **REAL** (observed on GitHub), **LOCAL** (this host, real VMs), **SIMULATED** (fake GitHub / unit tests), **UNTESTED**.

## 0. Pull request
PR #1440 `[CI] Self-hosted runners: per-job profile routing, off by default` (`ci/self-hosted-integration` into `dev`): opened 2026-12-05, not merged, branch protection untouched. Checks at the last look: 20 of 26 passed, `unit`/`api`/`rbac-idor`/`playwright-smoke` still running, none failed (see the PR for the final result). `CI_SELF_HOSTED` is unset. Merge and activation are the owner's (`docs/ci-company-rollout.md`).

## 1. Releases
| What | Identifier | State |
|---|---|---|
| Installed on the host | release `bcf24ba21d12` (`/opt/digibull/ci/current`), files verified against git | installed; controller **disabled and inactive** |
| Tested by the real canary | `bcf24ba21d12` on `solutionsDigibull/BAM`, runs 47487850324, 47490814491, 47491036507, 47491321978, 47491609609 | REAL pass (`docs/ci-canary-acceptance.md`) |
| Integration branch for the company PR | `ci/self-hosted-integration` (local, cut from `dev` `ef9769a3`; CI paths only; routing off by default) | prepared, not pushed |
| Golden guest image | `golden-20261204T103047Z` is `current`; candidate `golden-20261205T045438Z-deps` (baked caches) preserved, **not promoted** | `docs/ci-cache-design.md` |
| Runner / Compose in guest | Actions runner 2.338.2, Compose 5.8.1 | `ci.env` |
After merging the PR, reinstall from the merge commit (`sudo bash ops/ci/install.sh`); rollback `--rollback` (earlier releases remain under `/opt/digibull/ci/releases`).

## 2. Repository and workflow configuration
Only `solutionsDigibull/BAM`. Routing variable `CI_SELF_HOSTED=true` (unset = everything hosted, identical to `dev`). Self-hosted jobs, each with its own profile label: **xs** secret-scan, hadolint, dependency-audit, bandit; **s** lint, contract-drift, temporal-replay. Hosted always: unit, api, compose-smoke, rbac-idor, types, image jobs, release, deploy, playwright. Required checks, branch protection and workflow permissions are untouched. Forks: workflow expression falls back to hosted and the controller refuses them (`CI_ALLOW_FORKS=0`). Exact merge/activation/rollback: `docs/ci-company-rollout.md`.
Credentials: company PAT `0400 sbam-ci-ctl` (Administration write, Actions read); the broad `gh` login is never used by the controller; no personal-repository credential exists any more.

## 3. Control (all on the host; `sudo`)
| Action | Command |
|---|---|
| Pause intake (jobs finish) | `touch /srv/data/ci/state/PAUSE`; resume `rm` it |
| Start / stop | `systemctl enable --now sbam-ci-controller` / `systemctl disable --now sbam-ci-controller` (stop leaves the VMs to their `RuntimeMaxSec`; `ci-vmctl gc` cleans) |
| Status | `cat /srv/data/ci/status/status.json`, `journalctl -u sbam-ci-controller`, `ci-vmctl active` |
| Kill one job | `ci-vmctl stop <id>` |
| Stop routing at once | delete the repository variable `CI_SELF_HOSTED` |
Activation limits for `ci.env`: `CI_PROFILES_FILE=/etc/digibull/ci-profiles.json`, `CI_MAX_JOBS=2`, `CI_ALLOW_FORKS=0`. Today's `ci.env` still has `CI_MAX_JOBS=1` and the legacy label; the change is rollout step 5.

## 4. Profiles and concurrency
| Label | vCPU / RAM | Jobs |
|---|---|---|
| `sbam-ci-xs` | 1 / 1 GiB | secret-scan, hadolint, dependency-audit, bandit |
| `sbam-ci-s` | 2 / 2 GiB | lint, contract-drift, temporal-replay (api measured, kept hosted) |
| `sbam-ci-m` | 4 / 4 GiB | not routed yet (types, image jobs measured) |
| `sbam-ci-l` | 4 / 8 GiB | not routed (playwright measured); 8 GiB is the ceiling and is not raised |
Initial concurrency 2. `sbam-ci.slice`: MemoryMax 10 GiB, MemoryHigh 9 GiB, no swap, CPU/IO weight 20. The controller refuses a configuration where `max jobs x (VM RAM + 256 MiB)` exceeds the slice. Admission also holds on low available memory, free disk, load and memory/IO pressure (PSI). Jobs queue on GitHub while held. Numbers: `docs/ci-profiling-findings.md`. REAL: each profile's size verified from inside real jobs; queueing with cap 2.

## 5. Monitoring and alerting
Metrics textfile `sbam_ci.prom` (node_exporter dir): `sbam_ci_job_vms_running`, `sbam_ci_admission_held`, `sbam_ci_controller_last_tick_timestamp_seconds`, `sbam_ci_job_dirs`, `sbam_ci_data_free_bytes`, `sbam_ci_golden_image_age_seconds`. **No alert rules are installed.** Recommended (not done): controller tick older than 120 s while enabled; `job_vms_running` above the cap or `job_dirs` non-zero when idle for 30 min; `admission_held` for over 1 h; data free below 80 GiB; any kernel OOM line mentioning `sbam-ci`.
Read-only collectors now running (bounded): `swapwatch` (24 h from 2026-12-05 10:57 IST, `/srv/data/ci/logs/swapwatch.log`) and `hostcap-shadow` (7 d, `/srv/data/ci/logs/hostcap-shadow.jsonl`).
Swap finding so far (not final): one swap-out of 290 MiB at 11:24 IST with **0 CI VMs** and 33 GiB page cache; the swapped pages belong to idle developer-VM QEMU processes and a Node server. No CI-attributable swap event has been logged. Final harvest after 2026-12-06 11:00 IST: `sudo grep -c '^===' /srv/data/ci/logs/swapwatch.log`; keep the log.

## 6. Failure recovery and rollback
Controller crash or restart mid-job: REAL (two VMs kept running, re-adopted, scheduling continued). Cancel from GitHub: REAL (VMs gone in about 24 s). Timeout: REAL (`timeout-minutes` shows as `cancelled`). Cleanup after every run: 0 runners, 0 VMs, 0 job directories. Failure table and procedures: `docs/runbooks/ci-runbook.md`. Rollback: variable, PAUSE, `install.sh --rollback`, revert the merge. SIMULATED only: node crash and network partition on hardware.

## 7. Remaining security gates
1. Fork boundary (`docs/ci-fork-security-review.md`): seven layers reviewed, two fixed and unit-tested today (fail-closed head repository; runner-theft hold). Owner must confirm the GitHub settings (layer L1, not readable from this host). Real fork-PR test **not run** (needs a second account; a private isolated dry-run instance is prepared in `docs/ci-fork-refusal-test.md`); fork workloads stay forbidden.
2. Owner GitHub settings (outside-collaborator approval, read-only workflow permissions): owner action.
3. PAT is a long-lived repository-scoped token; a GitHub App is the stronger identity (not built).
4. `sbam-ci-release` (trusted release label) stays refused by `ci-vmctl`; deploy workflows never self-hosted.
5. Guest sshd hardening at the next image rebuild.
6. Public exposure of the earlier personal-repository push is **not recallable by branch deletion**: the GitHub Support removal request and the exact commit list are prepared in the owner-held record (not published); the owner submits it.

## 8. Server 2 relocation
Needs: `/dev/kvm`, a separate PAT, own `ci.env` (repo, paths, DNS allow, floors), own `capacity.json`, golden image rebuilt from the checksummed base (about 10 min), `acceptance.sh` and `acceptance_github.py` passing, then two controllers briefly (first-come, each capped), PAUSE on node 1, remove its token. Design and node ids: `docs/ci-multinode-design.md`, `docs/ci-integration-plan.md` (stage 10). No controller redesign needed. UNTESTED on real second hardware.

## 9. HostCap integration status (ADR 0059, `docs/ci-hostcap-live-integration-plan.md`, `docs/capacity-integration-contract.md`)
* **Governor:** done and unit-tested (49 tests): atomic leases, weighted fair queue, conservative backfill, nested guest accounting (charged once), borrowable/non-borrowable floors, lease reconciliation, crash reaping, emergency/reclaim limited to preemptible CI, observe-only adapter mode, read-only observation commands.
* **Ledger runtime setup (LIVE since 2026-12-05, approved):** group `digibull-capacity` (controller user is the only member), `/run/digibull/capacity` `2775 root:digibull-capacity` via `/etc/tmpfiles.d/digibull-capacity.conf` (recreated every boot), initialised for the current boot. The release install adds `hostcap-ledger-init.service` (before the controller; stamps the boot) and a 1-minute self-healing timer. Isolated verification, no reboot: `sudo ops/capacity/verify-ledger-lifecycle.sh` = 27 of 27 (tmpfiles mode, unit syntax and ordering, missing-directory recovery, stale lease reconciliation, foreign-boot / corrupt / operator-held / incomplete ledger, missing or corrupt capacity config, cross-user sharing). Also verified with real systemd as transient units carrying the unit's exact sandbox (controller user, group, `ProtectSystem=strict`): init on the live directory, and recovery after the (empty) directory was removed, which found and fixed a real bug (a missing `ReadWritePaths` directory stopped the unit at namespace setup, status 226; now `-/run/...`). Not tested: an actual reboot (not allowed); the installed unit pair itself arrives with the next release install.
* **Fail closed for CI:** a missing, uninitialised, foreign-boot, corrupt or incomplete ledger, or a missing/corrupt capacity config, refuses governed admission (exit 3/5; the controller holds the job). Observers fail open so no production start is ever blocked. After `repair` the ledger stays closed until an operator runs `hostcap.py init-ledger`.
* **S0 shadow:** running (`hostcap-shadow`, 7 days from 2026-12-05 09:50 UTC). At 09:01 UTC developer-VM memory read 14.8 GiB against 11.8 GiB declared (flagged UNDER-DECLARED; server owner asked for the correct declaration). CI cannot take memory beyond all floors regardless.
* **S1 adapters (approved for development and isolated testing 2026-12-05):** each runtime owner implements its own, observe-only. CubeSandbox + hosted BAM: session `admin-a8` (confirmed the Cube numbers; will not wire anything without the server owner's window); developer VMs: the `server` session (asked 2026-12-05, no reply yet); Instant Shell: `admin-08`/`admin-1a` asked whether they own it. No adapter is attached to any production runtime; no guest is restarted to attach accounting; the user of each adapter must be added to `digibull-capacity` by the server owner at activation.
* **S2-S4:** separate approval gates (enforced floors, fail-closed production admission, emergency timer). `CI_CAPACITY_CMD` is unset: the controller does not use HostCap on the host yet. No existing workload was restarted, throttled, limited or terminated.

## 10. Open items and owners
BAM test defects #1436-#1439 (unassigned, forwarded). Cache not promoted (one measured pair: -7 s of 137 s, +1.25 GB; repeat 3 pairs before any decision). `unit`, `api`, `compose-smoke`, `rbac-idor` stay hosted.
