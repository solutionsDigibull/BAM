# Shared CI: acceptance report (2026-12-04)

Decision: [ADR 0055](adr/0055-shared-ci-runners.md). Architecture: [ci-architecture.md](ci-architecture.md). Benchmarks: [ci-benchmark-report.md](ci-benchmark-report.md).
Raw evidence: `docs/evidence/ci-2026-12-04/` (passing runs in `acceptance/`, `github-acceptance-run*.jsonl`, `benchmark/`; **failed and superseded
runs are kept in `failed-runs/` with a README**; nothing was edited or deleted to make a run look better).

**Verdict:** the execution plane (ephemeral KVM job VMs, host egress filter, limits, lifecycle, upgrade/rollback) is accepted on this host.
The GitHub-facing path is verified up to, but not including, a real workflow job. That last step needs a push and owner settings, so it is
**blocked**, not passed. The controller has **not** been started and repository routing is **not** activated.

## 1. Status by capability

Legend: **VERIFIED** = observed on this host with raw evidence. **SIMULATED** = exercised against a fake or a stand-in, real mechanism not
reached. **BLOCKED** = needs an action this session may not take (push) or the repository owner. **UNTESTED** = not exercised.

| Capability | Status | How / evidence |
|---|---|---|
| PAT valid, repository reachable, Actions + Administration read | VERIFIED | read-only calls (200, admin on `solutionsDigibull/BAM`, 4,900/5,000 quota left) |
| Administration: write (create runner registrations) | VERIFIED | JIT config minted and runner deleted for real (`github-acceptance-run2.jsonl` G1) |
| Ephemeral runner registers from a job VM and comes online | VERIFIED | 20 s from launch; one-off label only (G2, G3) |
| Registration removed / job closed / VM and disk destroyed | VERIFIED | G4: runner deleted on GitHub, controller closed it in 2 s, VM and disk gone, no registration left |
| Runner ephemerality as reported by GitHub | UNTESTED | the runners API does not expose an `ephemeral` field; rests on GitHub's documented JIT semantics. First run asserted it weakly; the assertion was removed, not kept as a pass |
| No default label can attract existing jobs during the live test | VERIFIED | test runners carry a random `ci-acc-<hex>` label; none of the 26 workflow jobs can request it; every runner deleted in `finally`, `sbam-ci runners left on GitHub: []` |
| Controller crash recovery (ledger adoption, unrecorded VM stopped, stale/orphan runners swept, foreign runners untouched) | VERIFIED (simulated crash) | G5a-e: a *new controller instance* over the same ledger, with real VMs and real runner registrations. A `kill -9` of the systemd service was not performed (controller not started) |
| qemu crash and orphan cleanup | VERIFIED | acceptance: `pkill -9` of one test VM, `gc` removed disk and unit |
| Rejected / revoked token | VERIFIED (real 401) + SIMULATED (revocation of the real PAT) | G6 real 401 from GitHub with a garbage token: clean error, no token in message, 300 s poll; the real PAT was not revoked |
| Rate limiting (429, 403 + `Retry-After`/`x-ratelimit-reset`) and outages (5xx) | SIMULATED | 5 unit tests against a local fake API; real limit not triggered (quota check G7 is real) |
| Successful / failed / cancelled / timed-out **GitHub jobs** | BLOCKED | needs a workflow on a pushed branch. Substitutes verified: VM runs a script and exits (success), non-zero exit propagates (`CI-SELFTEST-EXIT 7`), `ci-vmctl stop` mid-run (cancel), systemd kills a non-terminating VM at its limit (76 s for a 75 s limit) |
| Fork pull request protection | SIMULATED | `trust_of` decision table and controller tests (fork, `pull_request_target`, `workflow_run`, release label from a PR); no real fork PR opened |
| Isolation from BAM api, Postgres, OpenBao, Keycloak, Temporal, Bifrost, LAN, tailnet, bridges, metadata | VERIFIED | 29 targets probed from inside a job VM, all blocked; public 443 and DNS allowed; ports 22/25/8080 blocked (`acceptance/probe.result`) |
| Secret isolation | VERIFIED | VM user cannot read the token or list `secrets/`; no non-empty SSH key in the guest; no host share; no host Docker socket; PAT never leaves the controller user; JIT config single-use and shredded before job code runs (by inspection of `ci-run-job`, not observed from a live job) |
| Fresh disk per job, golden image immutable | VERIFIED | second job sees no marker/cache/pulled image; golden sha256 unchanged across jobs |
| CPU, RAM, disk, process, time limits | VERIFIED | guest memory exhaustion contained; disk fill stops at quota; 6,000-process storm contained (host load 4.19 to 3.81, BAM 2.2 to 2.3 ms); systemd time limit; slice ceiling killed two 8 GiB VMs (see benchmark) |
| Concurrency limit from measurements | VERIFIED | 1 x 8 GiB safe; 2 x 4 GiB safe; 2 x 8 GiB OOM-killed (benchmark report) |
| Golden image rebuild | VERIFIED | one real rebuild (06:27 to 06:37), 16 GiB, digests in manifest, `qemu-img check` clean |
| Golden image upgrade and rollback | SIMULATED | mechanism with a byte-identical copy: running job keeps its image, new job uses the new one, `golden.sh rollback` restores, both boot. A rebuilt image with different contents was not swapped under a running job |
| Program release upgrade and rollback | VERIFIED | `install.sh` -> new immutable release, `--rollback` -> previous, re-deploy; controller not started by the installer; egress filter loaded after each |
| Egress filter fail-closed | VERIFIED | table deleted: `ci-vmctl` refuses to start; unit restores it |
| Controller privilege separation | VERIFIED | sudo for exactly `start/stop/active/gc` of the installed path; no `selftest`, no other sudo, no kvm/docker group |
| Existing workloads unharmed | VERIFIED | BAM api, Keycloak, CubeSandbox gateway and Postgres latencies flat in every benchmark phase; CubeSandbox canary 5.1 s during the run vs 5.0 s before; no container was restarted during the acceptance or benchmark windows (one BAM container, `sbam-sbam-web-1`, restarted about 10:50 IST, before the first CI command of this session; all others up since before 11:00 IST) |
| Real BAM workflows on the VM (45-min `unit` job, Playwright, full Compose stack) | UNTESTED | the guest has Docker 26.1, Compose 5.8.1, BuildKit and the pinned images, but the real jobs' memory, time and disk were not measured |
| 3 or more concurrent VMs, multi-hour soak | UNTESTED | |
| IPv6 egress | UNTESTED | filter has ULA/link-local/loopback sets; guest IPv6 reachability not probed |
| Release-publication path (`sbam-ci-release`) | UNTESTED by design | `ci-vmctl` refuses release VMs until a registry credential path is approved |
| CubeSandbox `ci-runtime` principal for the sandbox tests | BLOCKED | owner action (token as a repository secret) |
| Second node | UNTESTED | design only ([architecture](ci-architecture.md) section 5); no second machine available |

## 2. Gate results

**VM acceptance** (`ops/ci/acceptance.sh`) on the deployed release: **43/43** in `acceptance/summary.txt`, plus the release gate re-run on its own (**6/6**, same file; it had
skipped itself in the full run because HEAD was already installed, so the gate was then changed to always exercise rollback and re-deploy). The earlier full run, **45/45**
(`acceptance-run5-45of45-before-oom-adj/`), included the release gate against a freshly created release. Gates: boot and identity, Docker/BuildKit/Compose, tools,
no host shares, no SSH keys, 29 egress probes, public HTTPS/DNS, fresh disk and immutable golden image, memory and disk ceilings, hard timeout,
cancel, crash cleanup, controller/VM user separation, fail-closed egress, process storm, image upgrade/rollback, release upgrade/rollback.

**Live GitHub** (`ops/ci/acceptance_github.py`): run 1 14/14, run 2 13/13 after removing the ephemerality assertion, and 13/13 again on the final deployed release (`github-acceptance-final.jsonl`). Every run left zero runners.

**Unit tests:** `server/tests/unit/test_ci_controller.py` (38) and `test_hostcap.py` (8): 46 pass; ruff, black, mypy strict clean.

## 3. Failures found and fixed (kept in `failed-runs/`)

| # | Found by | Defect | Fix |
|---|---|---|---|
| 1 | acceptance run 1 | **No job VM could boot** from the golden image the earlier session had marked current: 40 GiB golden disk vs 30 GiB job overlay, root partition past the end (`PARTUUID does not exist`) | golden disk 16 GiB (`CI_GOLDEN_DISK_GB`), build refuses golden >= job disk, `ci-vmctl` refuses a job disk smaller than the image; image rebuilt |
| 2 | run 2 | the job's output never reached the console (non-root writes to `/dev/ttyS0` give EIO), so 12 gates had nothing to read | harness captures to a root-opened file and copies it; harness moved from the golden image into the seed |
| 3 | hypothesis test | `ci-vmctl` sourced `ci.env` over the caller's environment: acceptance disk-quota test silently used 30 GiB | selftest mode honours caller sizes; production start never does |
| 4 | run 3 | 2 failures were **test errors** (guest loopback sshd; empty `authorized_keys` counted as keys). Assertions were made more precise, not removed; 17 internal-service targets were added | |
| 5 | run 4 | first output line glued to terminal escape codes (gate matched `^PROCS`); `install.sh` not executable; one post-rollback boot check failed once and did not reproduce | newline before output; executable bit; gate waits for the guest's exit marker. **The single non-reproduced failure remains unexplained**; it passed in two isolated and one full re-run |
| 6 | benchmark 1 | **two 8 GiB VMs under the 10 GiB slice were both OOM-killed** | controller refuses such a configuration (tested); concurrency limit from measurement; OOM preference |
| 7 | benchmark 1 | slice metrics read 0 (wrong cgroup path: `/sbam.slice/sbam-ci.slice`) | path discovered from systemd |
| 8 | benchmark 2 | harness crashed on a non-UTF-8 console byte and left a VM running | bytes-safe reads; leftover VM stopped, host verified clean |
| 9 | review of `install.sh` | with the PAT present the installer would have **started the controller**, and it enabled the unit (auto-start after reboot) | installer only restarts a controller that is already running and no longer enables it; unit disabled |
| 10 | review | guest `sshd` listens inside every job VM | not exposed (user-mode NAT, no forwards); **recommended for the next image rebuild: disable it** |

## 4. Housekeeping checks (concurrent sessions)

Final host check: no controller process, no VM, job directory empty, no `build-*` bake directory, no test image, egress filter loaded, one `current` link (release `bcebe3e1`,
deployed from HEAD; earlier releases `d710cc9e`, `02e47e8b`, `1b0e124f` from the first session and `1dcf07a8`, `333487a1`, `84aa0e91` from this one are kept for rollback).
`sbam-ci-controller` is **disabled and inactive**: the earlier session had enabled it, which with the PAT present would have made it start by itself after a reboot, so it was
disabled and the installer no longer enables it (activation: `systemctl enable --now sbam-ci-controller`, integration plan stage 2). The earlier 06:03 golden image (unbootable, 40 GiB) is still
on disk as the oldest of the three retained images; it must never be used as a rollback target and is dropped after two more rebuilds (retention is three deep). `/etc/digibull/ci.env` equals
`ci.env.example` except that it lacks `CI_ALLOW_FORKS=0` and `CI_GOLDEN_DISK_GB=16`, which are also the code defaults, so behaviour is identical; add them next time the file is touched.
All commits are local, authored by the repository identity, with no co-author or tool attribution; no secret appears in the tree (pattern scan).

## 5. What the owner must do (exact)

1. Review branch `ci/self-hosted-integration` (CI paths only, cut from `dev`) and merge it by the normal PR path (`docs/ci-company-rollout.md`).
2. GitHub, Settings, Actions, General: "Fork pull request workflows from outside collaborators" = **Require approval for all outside collaborators**;
   "Workflow permissions" = read-only; leave "Allow GitHub Actions to create and approve pull requests" off.
3. Real-job acceptance: on a branch of the repository add a workflow with `runs-on: [self-hosted, sbam-ci]` (success, failing, cancel and sleeping jobs),
   then `sudo systemctl start sbam-ci-controller` and run it; re-run this report's blocked rows. Pause with `touch /srv/data/ci/state/PAUSE`.
4. Only after step 3 passes: create the repository variable `CI_SELF_HOSTED` = `true` (superseded the earlier `CI_RUNNER_LABELS` design). Rollback = delete the variable.
5. For the CubeSandbox suites: `python3 compose/sandbox-host/cube_keys.py add ci-runtime developer`, store as a repository secret for those jobs only.
6. Rotate the PAT before its expiry (<= 90 days); prefer a GitHub App later.

## Addendum 2026-12-05: resource governance, runner profiles, optimization (HEAD `7fa6bc66` installed; controller disabled, routing off)

**VERIFIED (real VMs on this host, raw evidence in `docs/evidence/ci-2026-12-04/`)**
- Full acceptance `acceptance-final-v3`: **65/65** (the earlier 43 gates + sized-start refusals, per-VM cgroup caps, balloon option, governor lease/queue/nested/reaping against real units, release deploy/rollback/re-deploy).
- Live GitHub gate on the installed release `github-acceptance-final-v3/run.jsonl`: **13/13**, no runner left (two earlier attempts failed on a signature change and are kept beside it).
- Golden image `golden-20261204T103047Z` (buildx 0.39.1, Pango, fonts) boots, is `current`; rollback target is the previous valid image `golden-20261204T062704Z` (the older unbootable image is never selected: `golden.sh rollback` takes the newest non-current image).
- Controller: runner profiles by (workflow, job), slice-memory fit, backfill with starvation guard, PSI hold, persistent fair-queue ticket per GitHub job (cancelled when GitHub drops it), lease release on finish: 76 unit tests (hostcap 25 + controller 51), ruff, black, mypy clean for the tests.
- Real-VM queue stress (`pass15`): 8 mixed jobs, controller restart, `kill -9` of a VM, cancellation, BAM load (17,325 requests, 0 failed), CubeSandbox canary 4.8 s: no OOM, all rows reconciled, no lease or VM left; throughput 2.96x the legacy one-8-GiB-at-a-time configuration (`pass16`).
- Profile measurements with three-run repeats, size sweeps, concurrent cells, `memory.high` and `io.max` experiments, balloon and zram probes: `docs/ci-profiling-findings.md`.
**SIMULATED**: GitHub is a fake API in the stress harness (`ops/ci/stress_queue.py`); the 70 s jobs are synthetic.
**BLOCKED (needs a push or an owner)**: real workflow acceptance (pass/fail/cancel/timeout, fork PR, GitHub queue, cache hit rate), D1 review of workflow changes (compose-plugin guard, compose-smoke and rbac-idor on hosted, optional sharded rbac-idor), CubeSandbox / dev-VM adoption of `hostcap` (no confirmed owner), owner GitHub settings.
**NOT CLEARED**: `unit` on the 4 GiB profile (1 hang and 1 vitest failure in 5 runs, cause unknown); compose-smoke and sandbox-runner integration (> 8 GiB, hosted).
**UNTESTED**: dev-VM memory burst and BAM pipeline load coincident with CI; host-wide CPU saturation; `MemoryHigh` at the shipped 90 % (tested at 70 %); a second node; real cache hit rates; IPv6 egress.

## Addendum 2026-12-05 (second pass): review, labels, hardening, stability, multi-node simulation, canary preparation
Installed release `d066b6c0` (= HEAD at install time); controller disabled and inactive; no routing; nothing pushed.

**VERIFIED (real VMs on this host)**
- Full acceptance on HEAD: **70/70** (`ci-2026-12-05/acceptance-final-v4`): the 65 earlier gates + ledger fail-closed on corruption and `repair`, reclaim planner offering only preemptible leases, `shadow`, lease ttl clipped to `max_lease_s`.
- Live GitHub gate on the installed release: **13/13** (`ci-2026-12-05/github-acceptance-final-v4`; the first attempt failed G5e because the gate used a pre-node runner name; the controller was right, the test was fixed; both kept).
- Review fixes, each with tests: runner size comes from the profile label the job requests (a heavy job cannot match an undersized runner; two sizes or an unknown size are refused), ledger fail-closed, lock timeout, PID start-time, ttl clip, reclaim/emergency/shadow, node identity, `lost-race`, node-scoped sweep. 91 unit tests (governor 33, controller 58), ruff, black, mypy clean.
- Installed release vs HEAD `b6c9f489` reconciled: `ops/ci`, `ops/capacity`, the runbook were byte-identical between `7fa6bc66` and `b6c9f489`; everything after is the changes above (all deployed in `d066b6c0`).
- Host stress with abort guards (none fired): CPU saturation (host busy 99 %, load 25) BAM p95 7.8 ms, Keycloak 3.5, Cube gateway 2.0, canary 5.9 s (baseline 5.0); memory burst 16 GiB MemAvailable floor, no swap growth, no OOM; disk contention (see findings: `io.max` made neighbour fsync worse, not better; kept off); shipped `MemoryHigh` 90 % survived the former double-OOM scenario with no kill.
- Clean throughput comparison, 8 identical jobs, no injected failures: 683.7 s legacy vs 259.8 s (2.63x), BAM load 19-51 thousand requests, 0 failures.
- rbac-idor: id-level sharding 561 s (4) / 340 s (8) vs 1,725 s single, 2,262/2,262 tests, partition proven exact; pytest-xdist 549 s equal; neither adopted (D1 review).

**SIMULATED**: two-node operation (second controller, own ledger/helper/node id, one fake GitHub; `test_two_nodes_sharing_one_github_queue_converge_on_one_runner_per_job`); the 8-job stress uses a fake GitHub and synthetic jobs; the dev-VM memory burst is a stand-in process.

**BLOCKED**: real workflow acceptance and the canary (`ci-canary.yml`, `docs/ci-canary-plan.md`: done on `solutionsDigibull/BAM`, `docs/ci-canary-acceptance.md`; fork-PR refusal still open); D1 review of workflow changes; adoption of HostCap by CubeSandbox (`admin-a8`'s workstream), BAM and the developer-VM workstream, each requiring the server owner's approval, which no session can give; a physical second node.

**NOT CLEARED**: `unit` (9 runs at 4 GiB: 7 clean, 1 unexplained pytest hang, 1 vitest failure; four instrumented runs clean; stays hosted); `api` and `unit` cannot be sharded by any runner until about 25 tests get fixed parametrize ids; compose-smoke and sandbox-runner integration exceed 8 GiB (hosted).

**UNTESTED**: BAM pipeline workload on an isolated stack (needs more than 8 GiB), real developer-VM bursts, GitHub-side caches, queue, cancel-from-UI and fork PR behaviour, physical multi-node failure modes (partition, node crash), IPv6 egress.
