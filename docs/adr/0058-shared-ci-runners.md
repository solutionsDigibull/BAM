# ADR 0058: Shared CI on this infrastructure: ephemeral KVM job VMs, CubeSandbox kept for sandbox tests

- Status: Accepted
- Date: 2026-12-04

Detail: accepted; execution plane **verified on this host 2026-12-04** ([acceptance report](../ci-acceptance-report.md), [benchmark report](../ci-benchmark-report.md)); the first real GitHub workflow job is **blocked** on a push and owner settings. Evidence: `docs/evidence/ci-2026-12-04/` (failed runs kept in `failed-runs/`). Runbook: `docs/runbooks/ci-runbook.md`. Architecture and comparison with CubeSandbox: [ci-architecture.md](../ci-architecture.md). Host-wide capacity: [ADR 0059](0059-host-capacity-governance.md).

## Context

All 26 jobs of the 11 workflows run on `ubuntu-latest`. They need a real Docker daemon (service containers, `docker build`, scanner images, a docker.sock mount in two jobs), a full Compose (the workflows install a newer one than the hosted image ships), 45-minute test jobs and Playwright. `solutionsDigibull/BAM` is a **public** repository. This host already runs BAM (29 containers), CubeSandbox and three development VMs; a second identical machine will join later.

GitHub's own guidance: self-hosted runners "should almost never be used for public repositories", because any user can open a pull request and compromise the environment; ephemeral just-in-time (JIT) runners are the recommended registration method (docs.github.com, "Secure use reference"). Creating a repository JIT runner needs the fine-grained token permission **Administration: write** (token-permission table, `POST /repos/{owner}/{repo}/actions/runners/generate-jitconfig`).

## Options evaluated

| Option | Evidence | Verdict |
|---|---|---|
| **CubeSandbox microVMs as the runner / builder** | probed a real sandbox (`cubesandbox-microvm-probe.json`): 1 vCPU, 1 GiB cgroup, 1 GB overlay disk, no Docker/containerd/git/node/make/curl, no `/dev/kvm`, no internet unless a service principal passes `allow_out`; create 0.12 s. The pool is 8 one-vCPU sandboxes in total, 4 of them reserved for BAM | **Rejected as a builder.** It cannot run Docker/BuildKit, cannot hold the 45-minute `unit` job (Postgres service + uv + pnpm), and a CI burst would compete for BAM's reserved capacity. Right tool for **sandbox runtime, isolation and egress tests** |
| Lightweight controller with CubeSandbox as its execution backend | same facts; would need a Docker-in-sandbox image the host cannot run (no nested virtualisation inside a microVM) | Rejected for the same reasons |
| **One persistent runner VM** (the obvious "dedicated KVM runner") | state, caches and credentials persist between jobs; a fork PR could poison later jobs | Rejected: GitHub's recommendation for untrusted code is a clean VM per job |
| **Ephemeral KVM job VM per job** (one JIT runner, one fresh copy-on-write disk over a read-only golden image, powered off after the job) with a small controller | prototyped and measured on this host (`ops/ci`, acceptance report) | **Chosen** |
| Kubernetes / ARC, Jenkins, Buildkite etc. | not needed: one host, one concurrent job, one repository | Not introduced (requirement: only on demonstrated necessity) |

## Decision

1. **Hybrid.** Builds and tests run in an **ephemeral KVM VM per job** (`ops/ci`: 4 vCPU, 8 GiB, 30 GB virtual disk, one job). **CubeSandbox is used only for what it is for**: the workflows' sandbox runtime/isolation/egress tests reach it through the existing authenticated gateway with a dedicated CI principal (`cube_keys.py add ci-runtime developer`, `max_live` 2 of the shared pool of 4, so BAM keeps its 4). No new gateway code.
2. **Three security boundaries, never one runner for all.**
   - *Untrusted* (pull requests from the repository's own branches, pushes, schedules): label `sbam-ci`; no secrets; egress limited by the host to DNS and public TCP 80/443; **fork pull requests are refused by the controller by default** and the workflow routing sends them to GitHub-hosted runners (so fork code never reaches this hardware).
   - *Trusted release publication* (push to `main` / `vX.Y.Z` tags of this repository): label `sbam-ci-release`; **prepared, not activated** (`ci-vmctl` refuses release VMs until a registry credential path and an environment are approved).
   - *Privileged deployment*: stays on GitHub-hosted runners; `deploy*.yml`, `prereqs.yml` are not routed to self-hosted at all.
3. **No inbound ports.** The controller polls the GitHub API for queued jobs (no webhook), mints a single-use JIT config per job, and passes it to the VM on a seed disk; the GitHub token never enters a VM. Registration is deleted when the job ends; a systemd time limit kills a VM whatever the controller does.
4. **Host-enforced limits** instead of in-guest rules (a job is root in its VM): the qemu process runs as its own user and an nft table matches `meta skuid`; a `sbam-ci.slice` (CPU weight 20, IO weight 20, 10 GiB memory ceiling, no swap) so BAM, CubeSandbox and the development VMs win every contention; admission control (concurrency 1, host memory, disk and load floors, an operator PAUSE file).
5. **Routing without replacing workflows.** One repository variable, `CI_SELF_HOSTED` (`true` enables), gates routing; unset means `ubuntu-latest` exactly as today, so the switch and the rollback are one variable and the required-check names do not change. Each eligible job names its own profile label (`sbam-ci-xs`, `-s`, `-m`, `-l`) in its `runs-on`; a job is eligible only when its measured profile is stable (`docs/ci-profiling-findings.md`). The expression falls back to `ubuntu-latest` for pull requests from forks, and the controller refuses forks independently (`CI_ALLOW_FORKS=0`). Amended 2026-12-05 (supersedes the first design, one variable holding a label list for all jobs, which would also have routed `unit`).
6. **Independent and portable.** A shared component under `ops/ci` with its own env file, releases and rollback (same model as CubeSandbox); nothing refers to BAM's database, authentication or UI. A second node runs the same release with its own env and its own runner names.

## Consequences

- A runner VM costs a boot (see acceptance) and a fresh Docker cache per job; the golden image preloads every digest-pinned image the workflows use. Dependency caches are not shared between jobs on purpose (cache isolation); a read-only, lockfile-keyed cache layer can be added to the golden image if build times demand it.
- The PAT is a high-value secret (repository administration): root-owned file readable only by the controller user; a GitHub App with the same permission is the stronger long-term option.
- Remaining risk: a public repository. The design keeps fork code off this hardware; the repository settings that complete the protection are owner actions (approval for outside collaborators, restricting workflow permissions).
- Not decided here: automatic live deployment (CD stays inactive), the registry credential for release publication, a second runner node.

## Amendments after acceptance (2026-12-04)

Each item changes or sharpens the decision above; the evidence is in the acceptance and benchmark reports.

1. **Golden disk smaller than the job disk.** The job disk is an overlay of `CI_VM_DISK_GB` (30) over the golden image; a golden image whose root partition is larger than the
   overlay does not boot (`PARTUUID does not exist`). The golden disk is 16 GiB (`CI_GOLDEN_DISK_GB`) and cloud-init grows it to the quota. `golden.sh` refuses the other order and
   `ci-vmctl` refuses to start a job whose disk is smaller than the image. (The first image of the day, 40 GiB, could not boot a job VM.)
2. **Concurrency is a measured, enforced limit.** Decision 4 said "concurrency 1". Measured: 1 x 8 GiB and 2 x 4 GiB are safe; 2 x 8 GiB under the 10 GiB slice are both OOM-killed within 15 s.
   The controller now refuses to start with `CI_MAX_JOBS x (CI_VM_MEM_MB + 256) > CI_SLICE_MEM_MAX_MB`, and CI VMs run with `OOMScoreAdjust=500`. Default stays 1 x 8 GiB.
3. **The installer never starts the controller.** Taking jobs is an explicit operator step (`systemctl start sbam-ci-controller`); an upgrade or rollback restarts it only if it was running.
4. **The controller backs off.** GitHub rate limits (`Retry-After`, `x-ratelimit-reset`), a rejected token (401: poll every 5 minutes) and outages (exponential, capped at 5 minutes) no longer produce a request storm.
5. **Acceptance harness lives in the seed, not the image.** The self-test runner is delivered by `ci-vmctl selftest` and is absent from production starts; the image holds only what a real job needs.
6. **Hardening still open:** disable `sshd` in the guest at the next image rebuild (it listens inside the VM; no inbound path exists, so this is defence in depth); run a real job end to end; apply ADR 0059.
7. **Nothing in the decision was reversed.** The comparison with CubeSandbox is now backed by a side-by-side of measured capabilities in [ci-architecture.md](../ci-architecture.md) section 3.

## Amendment 2026-12-05: runner profiles travel in labels; node identity

- **Why:** GitHub assigns a queued job to any runner that carries all of the job's labels. Sizing a runner by guessing from the job's workflow and name (the first implementation) could hand a heavy job to an undersized runner. The size must be a label the *job* requests.
- **Decision:** profile `p` is the label `sbam-ci-<p>` (prefix `CI_PROFILE_LABEL_PREFIX`). The controller mints each runner with the one profile label of the job it launches for; a job asking for two profile labels is refused; an unknown profile label is not served; a job with only the legacy `sbam-ci` label gets the default (largest) profile. `runs-on` in the existing workflows is unchanged until D1 adopts per-job labels (canary plan).
- **Nodes:** runner names are `sbam-ci-<CI_NODE_ID>-<job>`; a node sweeps only its own registrations; `lost-race` stops a VM whose runner did not receive the job. See `docs/ci-multinode-design.md`.
- Threat model and cache design: `docs/ci-threat-model.md`.
