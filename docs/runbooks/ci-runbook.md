# Shared CI runbook (ephemeral KVM job VMs)

Decision and rationale: [ADR 0055](../adr/0055-shared-ci-runners.md), host capacity [ADR 0056](../adr/0056-host-capacity-governance.md). Architecture and diagrams: [ci-architecture.md](../ci-architecture.md). Evidence and gate status: [ci-acceptance-report.md](../ci-acceptance-report.md), [ci-benchmark-report.md](../ci-benchmark-report.md). Rollout: [ci-integration-plan.md](../ci-integration-plan.md).

## What it is

```
 GitHub (queued job, label sbam-ci) <──poll 10 s, outbound HTTPS only── ci_controller.py  (user sbam-ci-ctl, holds the token)
                                                                │ sudo: exactly  ci-vmctl start|stop|active|gc
                                                                ▼
              ci-vmctl (root, validates everything) ──► systemd unit sbam-ci-vm-<job> in sbam-ci.slice (CPU/IO weight 20, 10 GiB cap)
                                                                ▼
   qemu as sbam-ci-vm: fresh copy-on-write disk over the READ-ONLY golden image + seed disk with ONE single-use JIT runner config
   guest: Docker + BuildKit + Compose + Actions runner; runs one job, deregisters, powers off; systemd kills it at CI_JOB_TIMEOUT_S
   egress: nft table sbam_ci on the HOST (uid match): DNS to the host resolver + public TCP 80/443 only
```

| Piece | Where |
|---|---|
| Programs (immutable release) | `/opt/digibull/ci/releases/<12 hex>/`, `current` link; five releases kept |
| Configuration | `/etc/digibull/ci.env` (no secrets; read by bash and systemd: no trailing comments, quote values with spaces) |
| Token | `/srv/data/ci/secrets/github.token` (0400, controller user) |
| Data | `/srv/data/ci/{images,jobs,state,status,logs}` |
| Units | `sbam-ci-nft`, `sbam-ci-controller`, `sbam-ci.slice`, `sbam-ci-gc.timer`, `sbam-ci-metrics.timer` |
| Metrics | textfile `sbam_ci.prom` in the node_exporter directory (running VMs, admission held, counters, golden image age, free disk) |

## Install, upgrade, roll back (idempotent; a release is a commit)

```
ops/ci/preflight.sh                       # hardware and tools; read-only
sudo ops/ci/install.sh --check
sudo ops/ci/install.sh                    # users, dirs, rendered nft table, sudoers, units, release; never writes the token, never enables or starts the controller
sudo ops/ci/golden.sh build               # several minutes; verified downloads; new golden image becomes current
sudo ops/ci/install.sh --rollback         # previous program release      |  sudo ops/ci/golden.sh rollback   # previous golden image
sudo ops/ci/acceptance.sh                 # real job VMs, no GitHub needed (about 15 minutes; also upgrades/rolls back the program release)
sudo -u sbam-ci-ctl env ... python3 /opt/digibull/ci/current/acceptance_github.py   # live GitHub gate, one-off labels (see its header)
sudo ops/ci/benchmark.py --evidence DIR   # controlled load next to BAM/Cube; stops itself on memory, swap or latency limits
sudo systemctl enable --now sbam-ci-controller   # the ONLY step that starts taking jobs (do it after the integration plan's stage 3)
```
**Sizing rules (enforced):** the golden disk (`CI_GOLDEN_DISK_GB`, 16) must be smaller than the job disk (`CI_VM_DISK_GB`, 30), and `CI_MAX_JOBS x (CI_VM_MEM_MB + 256)` must not exceed `CI_SLICE_MEM_MAX_MB`; the controller refuses to start otherwise. Measured safe: 1 x 8 GiB or 2 x 4 GiB.
Running jobs keep the image and the release they started with. The controller refuses to start a VM when the egress filter is not loaded.

## Owner actions on GitHub (exact; nothing here was done by me)

1. **Token** (needs admin on `solutionsDigibull/BAM`): GitHub → Settings → Developer settings → Fine-grained personal access tokens → Generate. Resource owner `solutionsDigibull`, **only** repository `BAM`, repository permissions **Actions: Read** (list queued runs/jobs) and **Administration: Read and write** (create/delete runners; `generate-jitconfig` needs it), nothing else, expiry ≤ 90 days. If the organisation requires approval, an owner approves it. A GitHub App with the same two permissions is the better long-term identity.
2. **Install it** on this host (paste, then Ctrl-D; it is never echoed or logged): `sudo install -m 0400 -o sbam-ci-ctl -g sbam-ci-ctl /dev/stdin /srv/data/ci/secrets/github.token` then `sudo systemctl start sbam-ci-controller`. Revoke = delete the token on GitHub (the controller then logs 401s and starts nothing) and remove the file.
3. **Repository settings** (Settings → Actions → General): "Fork pull request workflows from outside collaborators" → **Require approval for all outside collaborators**; "Workflow permissions" → read-only; leave "Allow GitHub Actions to create and approve pull requests" off. Required status checks and branch protection are untouched.
4. **Routing switch:** after the integration PR is merged (docs/ci-company-rollout.md), create the **repository variable** `CI_SELF_HOSTED` = `true` (Settings → Secrets and variables → Actions → Variables). Only the jobs that name a profile label in `runs-on` move (xs: secret-scan, hadolint, dependency-audit, bandit; s: lint, contract-drift, temporal-replay); everything else stays hosted. Rollback of the whole feature = delete the variable (every job returns to `ubuntu-latest` on the next run).
5. **CubeSandbox principal for the sandbox tests:** `python3 compose/sandbox-host/cube_keys.py add ci-runtime developer`, store the token as a repository **secret** only for the jobs that run the CubeSandbox suites (never printed in logs).

## Operating

| Task | Command |
|---|---|
| Stop taking jobs (running jobs finish) | `sudo touch /srv/data/ci/state/PAUSE` (remove to resume) |
| Status | `systemctl status sbam-ci-controller`, `journalctl -u sbam-ci-controller`, `cat /srv/data/ci/status/status.json` |
| Running VMs | `sudo ci-vmctl active`; console of a live VM: `sudo ci-vmctl console <id>`; kept after the job: `/srv/data/ci/logs/<id>.console.log` (14 days) |
| Kill one job now | `sudo ci-vmctl stop <id>` (disk removed, runner registration deleted by the controller) |
| Clean orphans | automatic every 10 min (`sbam-ci-gc.timer`); manual `sudo ci-vmctl gc` |
| Revoke access | delete the token (GitHub) → controller idles; `sudo systemctl stop sbam-ci-controller` |
| Rebuild the golden image (new runner/Compose/pins) | edit `CI_RUNNER_VERSION`/`CI_COMPOSE_VERSION` in `ci.env`, `sudo ops/ci/golden.sh build` (about 10 minutes; check afterwards with `qemu-img check` and a boot via `acceptance.sh --only boot`; never leave an image current that has not booted a job) |
| Memory used by past jobs | `journalctl -u 'sbam-ci-vm-*' | grep 'memory peak'`; slice now: `cat /sys/fs/cgroup/sbam.slice/sbam-ci.slice/memory.current` |
| Reserved vs used across all runtimes | `python3 ops/capacity/hostcap.py report` (read-only; needs `/etc/digibull/capacity.json`, ADR 0056) |
| Housekeeping check (after incidents or concurrent sessions) | `pgrep -af ci_controller` (one or none), `sudo ci-vmctl active`, `ls /srv/data/ci/jobs` (empty when idle), `ls /srv/data/ci/images` (no `build-*` directory), `ls -l /opt/digibull/ci/current`, `systemctl is-enabled sbam-ci-controller` (disabled until activation) |

## Resource governance (ADR 0056; read `docs/ci-profiling-findings.md` for the numbers)

- **Runner profiles** (`/etc/digibull/ci-profiles.json`, enabled by `CI_PROFILES_FILE` in `ci.env`; release default file `ci-profiles.example.json`): profile = guest RAM, vCPUs, estimated
  duration. **A job selects its profile with the runs-on label `sbam-ci-<profile>`** (xs, s, m, l); the controller mints the runner with exactly that label, so GitHub can only give it to a job that asked for that size
  (a job with two profile labels, or an unknown one, is refused and logged; the legacy `sbam-ci` label means the default/largest profile). Sizes are provisional until the unit stability gate is cleared.
  To change one: edit the file, `systemctl restart sbam-ci-controller`; running jobs keep their size.
- **Admission order** (each tick): PAUSE, host memory/disk/load floors, memory and IO PSI (`CI_PSI_MEM_MAX`, `CI_PSI_IO_MAX`) hold everything; then per job the slice fit
  (`CI_SLICE_MEM_MAX_MB`, optional `CI_SLICE_CPUS`), then the governor (`CI_CAPACITY_CMD`). A job that does not fit stays `queued` on GitHub; smaller jobs may start ahead of it
  (backfill) until it has waited `CI_STARVE_S`, after which nothing passes it. `status.json`: `queued`, `reserved_mem_mb`, `held` (the reason).
- **Governor** (`ops/capacity/hostcap.py`): `report` shows floors, ceilings, reservations, observed use, protected memory, leases and the queue; `queue`, `leases`, `reconcile`,
  `cancel TICKET`, `release ID`, `shadow`, `reclaim` / `emergency` (dry run unless `--execute`; preemptible CI leases only), `repair` (after `ledger error ... corrupt`: admissions are refused until then). A lease is freed when its VM unit/pid is gone (60 s grace) or by the controller when the job finishes. Never edit the ledger by hand;
  `rm -rf /run/digibull/capacity` is safe (tickets and leases are rebuilt on the next tick; running VMs are then unreserved until the next tick re-acquires nothing: stop CI first).
- **Kernel backstops**: slice `MemoryHigh` = `CI_SLICE_MEM_HIGH_PCT` % of `MemoryMax` (default 90; the tested value was 70 %), per-VM `MemoryMax` = guest + 512 MiB, no swap; optional slice
  `IOWriteBandwidthMax` via `CI_SLICE_IO_WRITE_MAX` (measured to enforce its rate; `IOWeight` is a no-op on this NVMe: scheduler `none`). `CI_VM_BALLOON=1` adds free-page reporting.
- **Do not raise `CI_VM_MEM_MB` / `CI_SLICE_MEM_MAX_MB`** without a hardware measurement (record it in the findings doc); compose-smoke and the playwright stack exceed 8 GiB or sit at its edge.
- **Other runtimes** reserve through `hostcap.py acquire|run|release` (guest lease with `--inner-mib`, sandboxes with `--parent`); until their owners adopt it the pool is advisory for them.

## Failure table

| Symptom | Cause | Action |
|---|---|---|
| jobs queued, no VM | paused, admission held (`status.json` `held`), no token, label mismatch, fork PR | read `held`; `journalctl -u sbam-ci-controller` ("refusing job") |
| controller log "GitHub ...: HTTP 403/401" | token expired/revoked/missing permission | recreate the token (owner action 1) |
| VM starts, job never picked | runner registered under a different label | labels must be `[self-hosted, sbam-ci]` |
| `ci-vmctl: egress filter ... not loaded` | `sbam-ci-nft` stopped | `sudo systemctl restart sbam-ci-nft` (jobs are held, never unfiltered) |
| host memory pressure | CI over its share | lower `CI_SLICE_MEM_MAX_MB` / raise `CI_MIN_AVAIL_MEM_MB`, PAUSE |
| stale offline runners in GitHub | controller crash mid-job | swept automatically every 10 min (names `sbam-ci-*`) |
| a job VM drops to `(initramfs)` with `PARTUUID ... does not exist` | golden disk larger than the job disk | rebuild the golden image with `CI_GOLDEN_DISK_GB` < `CI_VM_DISK_GB`; `ci-vmctl` now refuses this combination up front |
| jobs killed together, kernel log `Memory cgroup out of memory ... sbam-ci.slice` | concurrency x VM size exceeds the slice ceiling | lower `CI_MAX_JOBS` or `CI_VM_MEM_MB` (the controller refuses such a configuration at start; this can only happen after hand-editing the unit or slice) |
| controller exits at start: `CI_MAX_JOBS=... exceeds CI_SLICE_MEM_MAX_MB` | sizing rule above | fix `ci.env` |
| log `tick failed ... HTTP 401 (retry in 300 s)` | token revoked, expired, wrong scope | owner action 1; polling is slowed to every 5 minutes, nothing else breaks |
| log `HTTP 403/429 ... retry in N s` | GitHub rate limit | automatic: the controller waits for `Retry-After` / `x-ratelimit-reset` (max 1 h); check quota with `GET /rate_limit` |
| `held: capacity: ...` in `status.json` | the optional capacity hook (ADR 0056) refused | `hostcap.py report`; free capacity or adjust the budget; remove `CI_CAPACITY_CMD` to bypass |

## Recovery procedures

| Situation | What happens by itself | What you do |
|---|---|---|
| Controller process crashes or is restarted | the new instance reconciles ledger, `ci-vmctl active` and GitHub: live VMs are adopted, unrecorded VMs stopped, stale runners swept | `journalctl -u sbam-ci-controller`; nothing required |
| A job VM's qemu dies | `gc` (every 10 min) or the next tick removes its disk and unit; the runner registration is deleted | none |
| Host reboot | job VMs are gone (disks removed by `gc`); runners become stale and are swept; nft table, slice and timers come back (enabled); the controller does **not** (disabled until activation, later enabled by the owner) | after a reboot, `systemctl is-active sbam-ci-nft`, then `systemctl start sbam-ci-controller` if it was active before |
| Egress filter not loaded | `ci-vmctl` refuses every start (fail closed) | `sudo systemctl restart sbam-ci-nft` |
| Bad golden image | running jobs keep theirs | `sudo ops/ci/golden.sh rollback` (the previous image), then boot-check |
| Bad program release | running jobs keep theirs | `sudo ops/ci/install.sh --rollback` |
| Everything wrong, stop now | | `sudo touch /srv/data/ci/state/PAUSE`; `sudo systemctl stop sbam-ci-controller`; kill VMs with `sudo ci-vmctl stop <id>`; delete the PAT on GitHub; remove the repository variable `CI_RUNNER_LABELS` (jobs return to GitHub-hosted runners) |
| Lost host | nothing is a system of record | recreate from the commit on the new host (relocation below); runners and the PAT are re-issued |

## Backup and recovery

Nothing here is a system of record. Recreate from the commit: `install.sh`, `golden.sh build`, the token (owner), `ci.env`. Back up with the host config: `/etc/digibull/ci.env` (no secrets). The ledger (`state/ci.db`) is a convenience: after loss the controller stops unrecorded VMs and sweeps stale runners. Golden images are rebuildable and kept three deep.

## Relocation and a second node

`ops/migration/portability-check.sh` (no host literals); copy `ci.env`, edit `CI_DNS_ALLOW`, paths, `CI_VM_USER` if needed; `preflight.sh`, `install.sh`, `golden.sh build`, `acceptance.sh`, then token. Two nodes: run the same release on both; runner names are random per job, jobs are served by whichever controller sees them first; per-node `CI_MAX_JOBS` and admission floors are the scheduling control, and a workload-specific label (e.g. `sbam-ci-gpu`) is one more entry in `CI_LABELS` on the node that has it. Controllers on two nodes can share one PAT only if each keeps its own file (revocation is then per token, not per node: prefer one token per node).

## Security model in one page

- Fork code is never served by default; unknown events (`pull_request_target`, `workflow_run`, comments) never; release label only for pushes to configured branches/tags of this repository, and release VMs are disabled.
- A job is root inside a throw-away VM: no host Docker socket (the VM has its own daemon), no host share, no host SSH key, no other VM disk, the token and OpenBao are unreachable (egress filter on the host + the VM user cannot read them). The only secrets a job sees are the ones GitHub injects into that workflow.
- Controller user: token and ledger only; cannot start qemu, has no kvm/docker group; sudo for exactly four `ci-vmctl` subcommands. VM user: qemu only; cannot read the token.


## Canary controller (temporary, same repository and token)
The canary runs the normal controller against `solutionsDigibull/BAM` with a TEMPORARY drop-in `/etc/systemd/system/sbam-ci-controller.service.d/canary.conf` (`EnvironmentFile=/etc/digibull/ci-canary.env`, template `ops/ci/ci-canary.env.example`: profile labels on, 2 jobs, forks refused). Start paused (`touch /srv/data/ci/state/PAUSE`), resume for the canary, then end it: `systemctl disable --now sbam-ci-controller`, delete the drop-in and `ci-canary.env`, `systemctl daemon-reload`. `ci.env` and the token are never edited. Canary workflows run only from `canary/**` branches (push trigger) and are the only workflow that requests `sbam-ci-*` labels.
Read-only swap instrumentation: `ops/capacity/swapwatch.sh` (log `/srv/data/ci/logs/swapwatch.log`, 24 h cap, stop with `systemctl stop swapwatch`).
