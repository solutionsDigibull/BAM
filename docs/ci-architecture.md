# Shared CI: architecture, why not the CubeSandbox gateway, and the second server

Companion to [ADR 0055](adr/0055-shared-ci-runners.md) (the decision), the [runbook](runbooks/ci-runbook.md) (operation), the
[acceptance report](ci-acceptance-report.md) (what was measured) and the [benchmark report](ci-benchmark-report.md).
**Verified** = measured on this host, evidence file named. **Assumption** = reasoned, not measured; marked as such.

## 1. Components and trust zones

```mermaid
flowchart LR
  GH[(GitHub Actions\nqueued jobs, label sbam-ci)]
  subgraph HOST[DigiBullServer1 - no inbound port for CI]
    CTL["ci_controller.py\nuser sbam-ci-ctl\nholds the PAT, polls 10 s"]
    VMCTL["ci-vmctl (root)\nthe ONLY privileged program\nsudo allows exactly 4 subcommands"]
    NFT["nft table sbam_ci\nmatches the qemu uid:\nDNS + public TCP 80/443 only"]
    subgraph SLICE[sbam-ci.slice: CPU/IO weight 20, 10 GiB, no swap]
      VM1["job VM (qemu as sbam-ci-vm)\n4 vCPU / 8 GiB / 30 GB overlay\nDocker + Actions runner, one job"]
    end
    GOLD[(golden image\nread-only qcow2)]
    BAM["BAM, CubeSandbox, dev VMs\n(win every contention)"]
  end
  GH -- "HTTPS poll (outbound)" --> CTL
  CTL -- "JIT config minted per job" --> GH
  CTL -- "sudo ci-vmctl start|stop|active|gc" --> VMCTL
  VMCTL -- "fresh COW disk + seed disk" --> VM1
  GOLD -. "backing file" .-> VM1
  VM1 -- "runner registers, runs ONE job, deregisters" --> GH
  NFT -. "filters" .- VM1
  VM1 -. "blocked: host, tailnet, LAN, bridges, metadata" .-x BAM
```

One job = one VM = one single-use runner registration. The GitHub token never enters a VM; a VM can reach the internet on 80/443 and
nothing private. Three boundaries (ADR 0055 §2): untrusted (`sbam-ci`), trusted release (`sbam-ci-release`, prepared, disabled),
privileged deployment (never self-hosted).

## 2. Job lifecycle

```mermaid
sequenceDiagram
  participant G as GitHub
  participant C as controller
  participant V as ci-vmctl
  participant M as job VM
  C->>G: GET queued runs + jobs (10 s)
  C->>C: trust_of(): fork / event / label -> refuse or serve
  C->>C: admission: cap, PAUSE, memory, disk, load
  C->>G: POST generate-jitconfig (single use)
  C->>V: start <id> untrusted  (JIT on stdin)
  V->>M: COW disk over golden, seed disk, systemd unit with RuntimeMaxSec
  M->>G: ephemeral runner takes the job
  M-->>G: result, runner deregisters, VM powers off
  C->>V: stop <id>  (disk removed)
  C->>G: DELETE runner (if still there)
```

Crash safety: the ledger (sqlite) is reconciled with `ci-vmctl active` and GitHub on every tick; a VM nobody recorded is stopped, a
vanished VM's runner is deleted, `ci-vmctl gc` removes orphan disks, and systemd kills a VM at `CI_JOB_TIMEOUT_S` even with no controller.

## 3. Why a dedicated QEMU path and not a CubeSandbox-gateway sandbox

The question: CubeSandbox already provisions isolated microVMs behind an authenticated gateway. Why does CI not simply create a sandbox
per job there? Measured facts first (evidence: `evidence/ci-2026-12-04/cubesandbox-microvm-probe.json`, `host-baseline.txt`):

| Dimension | CubeSandbox sandbox via the gateway | Ephemeral KVM job VM (`ops/ci`) |
|---|---|---|
| **What the job needs** (verified from the workflows) | Real Docker daemon, BuildKit, Compose, service containers, 45-minute `unit` job, Playwright | same list |
| **Capability** (verified) | 1 vCPU, 1 GiB cgroup cap, ~1 GB overlay disk, **no docker/containerd/git/node/make/curl, no /dev/kvm**; the 45-minute `unit` job (Postgres service + uv + pnpm) cannot run in it | 4 vCPU, 8 GiB, 30 GB quota, full Debian 13 with Docker 26.1 + Compose 5.8.1 + runner 2.338.2, digest-pinned scanner and service images preloaded (`golden-*.json`) |
| **Nested virtualisation** (verified) | The Cube host is itself a QEMU guest (`opencloudos9-cubesandbox`, 8 GiB, 4 vCPU) and its microVMs have no `/dev/kvm`: a Docker-in-sandbox or a VM-in-sandbox path does not exist | one level of KVM on the physical host |
| **Isolation** | Strong microVM boundary, policy-controlled egress (`allow_out`), evidence service for egress. Built for *untrusted generated code*, which is exactly what it is certified for | Same class of boundary (KVM) per job, host nft filter by uid, fresh disk per job (acceptance: `fresh`, `separation`) |
| **Secrets** | Principal tokens through the gateway; the CI PAT would have to sit beside BAM's certification tokens | PAT only for the controller user (0400), never in a VM; JIT config single-use |
| **Resource consumption** (verified pool: 8 one-vCPU sandboxes total, 4 reserved for BAM) | A CI burst competes with BAM's certifying runs for the same 8 slots and for the 8 GiB Cube VM | Own slice: CPU/IO weight 20, 10 GiB ceiling, no swap, concurrency 1; BAM/Cube/dev VMs win every contention (see benchmark report) |
| **Lifecycle** | TTL reaper, slot accounting, certify/freeze semantics tied to BAM | `RuntimeMaxSec` kill, `stop`, `gc`, ledger reconcile; no coupling to BAM tables |
| **Operational complexity** | Zero new infrastructure *if* it fit; it does not, so a Docker-capable image would have to be invented and the Cube host enlarged | One shared component (~1,000 lines: controller, helper, nft, units); its own env file, release dir, rollback |
| **Failure blast radius** | A CI bug or runaway job can exhaust the sandbox service that BAM certification depends on | A runaway job can exhaust only its own capped VM and slice |
| **Two-server future** | Cube is a single-host service; a second Cube host is a separate project | Same release + env file on node 2; no shared state (section 5) |

**Conclusion (unchanged from ADR 0055, now with the acceptance evidence):** CubeSandbox is the right tool for *sandbox runtime,
isolation and egress tests* and is used for exactly that, through the existing gateway with a `ci-runtime` principal. It is rejected as
the *builder* because it cannot run Docker (a hard functional gap, measured), because CI would compete with BAM's reserved capacity, and
because it would mix a high-value repository credential with BAM's certification path. No new gateway code was written, and the only
"duplicate" is the thin VM launcher, which exists because no existing service can host a Docker daemon in a clean VM per job.

Assumption (not measured): a future larger Cube microVM profile with Docker could change this; revisit only if the Cube vendor ships
nested KVM or a Docker-capable guest, and then replace `ci-vmctl start` while keeping the controller.

## 4. What is shared and what is not

Shared with the existing platform: the golden-image idea and the portability gate (`ops/migration/portability-check.sh`), node_exporter
textfile metrics, the same sudo/uid isolation pattern as CubeSandbox, and the CubeSandbox gateway for sandbox tests. Not shared on
purpose: credentials, slices, users, state, anything of BAM's (database, auth, UI).

## 5. Second Debian server

The control plane has no host literals except `ci.env`: repository, labels, paths, DNS resolver, VM sizes, admission floors.
To add a node: copy `ci.env` (edit `CI_DNS_ALLOW`, data paths, floors for that machine), `preflight.sh`, `install.sh`,
`golden.sh build`, `acceptance.sh`, install a **separate PAT** (revocation per node), start the controller.
Scheduling is first-come: each controller polls GitHub independently and mints a runner with a random name, so two nodes need no
coordination service; `CI_MAX_JOBS` and the admission floors are the per-node control, and a node-specific label (e.g. `sbam-ci-gpu`)
is one more entry in `CI_LABELS` on the node that has the hardware. Moving the workload entirely = start node 2, wait for it to pass
acceptance, `touch state/PAUSE` on node 1, remove node 1's token. Nothing in the design needs to change; the one thing that does not
travel is the golden image's base file (`CI_GUEST_IMAGE`, checksum verified) and a few GiB of image bake time per node.

## 6. Host capacity: one dynamic pool (ADR 0056)

```mermaid
flowchart TB
  subgraph HOST["one node: pool = physical RAM - host reserve"]
    direction TB
    FL["floors (guaranteed, borrowable where unused):\nBAM, CubeSandbox guest, developer VMs"]
    SH["shared headroom above all floors:\nanyone may lease it, queue decides who"]
    subgraph CIS["sbam.slice / sbam-ci.slice: MemoryHigh 90 % (backstop) then MemoryMax; no swap; CPU/IO weight 20"]
      V1["job VM: MemoryMax = guest + 512 MiB, CPUQuota, TasksMax, OOM adj +500\nsize from its runner profile (xs 1 / s 2 / m 4 / l 8 GiB)"]
    end
  end
  GH[("GitHub queue\n(jobs stay queued while held)")] --> CTL
  CTL["CI controller\nprofile = the runs-on label sbam-ci-<profile> the job asks for\nglobal holds: PAUSE, host memory/disk/load, memory + IO PSI\nslice fit, backfill, starvation guard"]
  CUBEQ[("CubeSandbox queue\n(its gateway, per-principal quotas)")] --> GOV
  CTL -- "acquire ci MiB --queue --ticket gh<job>" --> GOV
  GOV["hostcap governor (one ledger per node)\natomic lease | weighted fair queue | conservative backfill\nstarvation guard | nested guests | capabilities"]
  GOV -. "leases, tickets, fair-queue clock under flock" .- LED[("/run/digibull/capacity")]
  CTL -- "ci-vmctl start id trust mem cpus disk" --> V1
```

Layers, from the one that normally acts to the one that must not: (1) admission - the controller's global holds and the governor's atomic acquire refuse or queue work that
does not fit now, including on memory/IO pressure (PSI), so exhaustion means waiting; (2) `MemoryHigh` on the slice throttles and reclaims before the limit (measured: two VMs that
were both OOM-killed without it completed with it); (3) `MemoryMax` per VM and per slice contain a runaway to CI; (4) the kernel's OOM killer, which prefers CI (`OOMScoreAdjust=500`),
is the last resort and has not fired in any admitted run. Optional balloon + free-page reporting returns freed guest memory to the host but is never counted as capacity.

Nested guests are charged once: CubeSandbox's 8 GiB guest is one lease with `inner_mib`; each sandbox is a child lease against that inner capacity.
Second server: `hostcap detect` + `init` give the node its own config, `--require kvm,nested-virt` makes placement capability-aware, and the ledger is per node.

## 7. Failure containment

| Failure | Contained by | Evidence |
|---|---|---|
| Job exhausts guest memory, disk or processes | the guest's own limits; the VM is the unit of loss | acceptance `limits`, `procs` |
| Job never ends | systemd `RuntimeMaxSec` on the VM unit, even with no controller | acceptance `timeout` |
| Several jobs together exceed the slice | cgroup ceiling kills jobs, host unaffected; controller refuses such a configuration | benchmark run 1, unit test |
| Controller dies | VM time limit; ledger reconcile; `gc` | `acceptance_github.py` G5, acceptance `cancel` |
| GitHub unavailable, rate-limited, token revoked | backoff; running VMs still reaped | unit tests, G6 |
| Egress filter missing | `ci-vmctl` refuses to start (fail closed) | acceptance `separation` |
| Bad image or release | `golden.sh rollback`, `install.sh --rollback` | acceptance `golden`, `release` |
