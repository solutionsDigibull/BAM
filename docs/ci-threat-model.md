# Shared CI: threat model, privilege boundaries and cache design

Scope: self-hosted CI for `solutionsDigibull/BAM` (PUBLIC repository) on DigiBullServer1. Companion: [ADR 0058](adr/0058-shared-ci-runners.md), [ADR 0059](adr/0059-host-capacity-governance.md), [contract](capacity-integration-contract.md).

## Assets and trust zones
| Zone | Holds | Trusted with |
|---|---|---|
| GitHub (API, queue, cache service) | workflow definitions, job queue, JIT runner registration | nothing on the host |
| Controller (`sbam-ci-ctl`, systemd, no root) | the PAT (0400), the ledger, status.json | minting JIT configs, calling `sudo ci-vmctl start|stop|active|gc` only |
| `ci-vmctl` (root, the only privileged program) | validated sizes, job ids | starting/stopping qemu units of the CI user in `sbam-ci.slice`; takes no path, command or qemu argument from its caller |
| Job VM (ephemeral KVM guest, user `runner` with sudo INSIDE the guest) | one job, one JIT config, a fresh overlay | nothing outside itself |
| Host services (BAM, Postgres, OpenBao, Keycloak, CubeSandbox, dev VMs, tailnet, LAN) | production data | unreachable from a job VM (nft egress filter by uid: public TCP 80/443 and DNS only) |
| Capacity ledger (`/run/digibull/capacity`, group `sbam-ci-ctl`) | sizes, ids, unit names, pids | advisory: not authenticated |

## Threats and what stops them
| # | Threat | Control | Evidence / status |
|---|---|---|---|
| T1 | Fork PR code runs on the host | `CI_ALLOW_FORKS=0`: fork runs are never served; workflow routing falls back to hosted; owner approval for outside collaborators | unit-tested, live gate G-fork; GitHub-side settings are owner actions |
| T2 | Job escapes the VM | KVM isolation, no host shares/devices, DevicePolicy closed, NoNewPrivileges, user separation | acceptance gates (identity, devices) 65/65 |
| T3 | Job reaches internal services | host egress filter keyed on the qemu uid, 29 probes incl. container IPs and loopback via the NAT gateway | acceptance |
| T4 | Job steals the PAT or other secrets | PAT never enters a VM; JIT config is single-use and root-only in the guest; no `secrets.*` for fork PRs; deploy*/prereqs workflows never self-hosted | acceptance (secret isolation), runbook |
| T5 | **A heavy job is handed to an undersized runner / a job picks the wrong size** | the size travels in the runs-on label the JOB requests; each runner is minted with exactly that one profile label; GitHub only assigns a job to a runner carrying all the job's labels; two profile labels on one job are refused; legacy label = default (largest) profile | `test_each_job_gets_a_runner_that_carries_exactly_its_own_profile_label`, canary `profile-*` jobs assert CPU/RAM |
| T6 | Two nodes/controllers run the same job | `lost_race` check stops the VM whose runner did not get the job; node-scoped runner names so a node never deletes another's registrations | two-node simulation test; physical second node untested |
| T7 | Resource exhaustion of the host (OOM, swap, IO) | admission by reservation, PSI holds, slice MemoryHigh/MemoryMax, per-VM MemoryMax, OOM preference | measured, findings doc |
| T8 | Ledger corruption/forgery makes the governor over-grant | fail closed on corrupt/unreadable ledger or wedged lock (exit 5, `repair`); pid reuse detected by kernel start time; ledger group limited to operators; kernel limits are the enforcement | unit-tested; forging by a group member is NOT prevented (documented limit) |
| T9 | Stale or lost leases leak capacity forever | liveness by unit/pid + 60 s grace; lease ttl clipped to `max_lease_s`; controller releases on finish; `reconcile` | tests + acceptance (real unit reaping) |
| T10 | Emergency preemption stops production | `emergency` can only name leases of `preemptible` runtimes; CubeSandbox, BAM and dev VMs are non-preemptible; dry run unless `--execute` and root | unit-tested |
| T11 | PAT compromise | stored 0400 for the controller user; Administration:write scope (a GitHub App is the stronger identity: owner decision) | open risk |
| T12 | Cache poisoning / cross-job secret leakage (below) | design below | design; real cache behaviour untested until GitHub runs |

## Cache design
Principles: a cache entry written by less-trusted code must never be read by more-trusted code; a cache never contains secrets; the job VM is destroyed so nothing persists locally.
1. **No host-persistent cache shared between jobs.** Every VM boots from the read-only golden image plus a fresh overlay; a job cannot leave anything for the next job (acceptance: fresh-disk gate).
2. **GitHub Actions cache (setup-uv, setup-node pnpm cache)** is scoped by GitHub per branch: a pull-request run reads its base branch cache and writes only its own scope; fork PRs do not run here. Keys must come from lockfile hashes only (`server/uv.lock`, `client/pnpm-lock.yaml`), never from untrusted file contents or secrets. Do not cache `~/.docker`, `.env*`, credentials or build outputs that embed secrets.
3. **Trusted baseline in the golden image (optional, not built yet):** tool binaries and dependency caches produced by a trusted build of `main` lockfiles, baked read-only, so PR jobs start warm without being able to write the shared tier. Rebuilt on lockfile change by the operator, checksum-recorded in the golden manifest.
4. **Docker layers:** buildx `type=gha` cache scoped per branch (already in `ci.yml`); images pulled by digest (golden pre-pulls the pinned set).
5. **Release/publication jobs** (`sbam-ci-release` label, not enabled) never restore caches written by pull-request runs.
Measured locally: dependency install `make install` cold vs warm cache: see findings doc (cache-effect run). GitHub-side hit rates: untested until a canary run.

## Residual risks (owners)
Public repository on self-hosted hardware (GitHub discourages it; mitigated by T1); unauthenticated advisory ledger (T8); PAT scope (T11); developer-VM and CubeSandbox adoption of the governor is voluntary until their owners and the server owner approve.
