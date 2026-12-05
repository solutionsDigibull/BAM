# HostCap integration contract (for every runtime that starts memory or CPU on this host)

Status: proposal for adoption by the CubeSandbox, BAM, Instant Shell / developer-VM and CI owners. Governor: `ops/capacity/hostcap.py` v3, [ADR 0056](adr/0056-host-capacity-governance.md).
Nothing in this contract requires a runtime to change until its owner adopts it; step 1 is read-only.

## Classes
| Class | Meaning | Examples | Queue behaviour | Preemptible |
|---|---|---|---|---|
| **reserve** | production floor: never lent while the owner needs it | BAM containers, the CubeSandbox guest, the host reserve | owner's requests jump no queue but are never delayed by more than `max_lease_s` of a loan | never |
| **interactive** | started by people, expected to start promptly | developer VMs (Instant Shell) | waits for a loan to end, at most `reclaim_after_s`, then `emergency` may stop a batch lease | no |
| **batch** | borrows what the others do not use | CI job VMs | queues; holds nothing it cannot give back within `max_lease_s` | yes (`preemptible: true`) |

## Numbers every runtime declares in `capacity.json`
| Field | Meaning | CI value | Rule |
|---|---|---|---|
| `floor_mib` | guaranteed memory | 0 | measured use x 1.25, recorded with the measurement date |
| `borrowable` | the unused part of the floor may be lent | n/a | true only if the owner's requests queue through the governor, or the part lent is above observed x 1.25 |
| `max_lease_s` | longest a lease may promise (ttl is clipped to it) | 3,600 (= `CI_JOB_TIMEOUT_S`) | equals the runtime's own hard timeout (systemd `RuntimeMaxSec`) so the promise is enforced, not trusted |
| `preemptible` | `emergency` may stop it | true | only batch |
| `psi_max` | hold NEW leases above this memory pressure (some avg10, %) | 10 | |
| `emergency.reclaim_after_s` / `psi_critical` | production request waited this long / pressure this high: stop the lowest-priority newest batch lease | 120 s / 40 % | dry run unless `--execute` and root |

**Reclaim latency (worst case) for a production request** = time until the first batch lease it needs ends = min(`max_lease_s` remaining, `reclaim_after_s` + stop time). With the CI numbers: <= 120 s plus about 10 s to stop a VM. **Production never waits for a CI job to finish**; the batch job fails and GitHub keeps it queued for a re-run.

## Calls (all exit codes: 0 granted, 3 not now (reason on stdout), 4 capability missing, 5 ledger unusable (fail closed))
```
hostcap.py shadow [--strict]                                   adoption step 1: declared vs observed per runtime, read-only
hostcap.py acquire RUNTIME MIB --id ID [--cpus N] [--unit U | --pid P] [--ttl S] [--require kvm,nested-virt]
                   [--parent LEASE --inner-mib M] [--wait S | --queue --ticket T]
hostcap.py bind ID --unit U | --pid P          attach the liveness handle (a pid is stored with its kernel start time: a reused pid does not keep a lease alive)
hostcap.py release ID | cancel TICKET
hostcap.py run RUNTIME MIB [--cpus N] [--wait S] -- CMD...    reserve, run, release: for any launcher script
hostcap.py reclaim RUNTIME MIB [--execute] | emergency [--execute]   planner / policy (preemptible leases only)
```
A runtime that cannot call a CLI may import the module (`acquire`, `release`, `fits`); the file ledger is the contract (`/run/digibull/capacity/*.json` under `flock`, 10 s lock timeout, corrupt file => refuse and `hostcap.py repair`).

## Per runtime
* **CubeSandbox** (owner: the CubeSandbox / hosted-BAM workstream on `~/BAM` branch `cubesandbox-local-host`, session `admin-a8`, confirmed 2026-12-05; `admin-08` wrote only the early host-side ensure script and owns neither runtime). Constraints given by the owner, all honoured here: account the guest as ONE nested block of 4 vCPU / 8 GB and never count its sandboxes again (they are `--parent` leases, at most 8, which CubeMaster itself enforces: 8 one-vCPU/1 GiB sandboxes, `CUBE_GW_MAX_LIVE_TOTAL=8`, `CUBE_GW_MAX_LIVE_SHARED=4` so hosted BAM keeps 4); raise `CUBE_VM_CPUS`/`CUBE_VM_MEMORY_MB` and both limits together or not at all; the governor never throttles, pauses, stops or kills the guest, gateway, evidence service or sandboxes (`cubesandbox` is `preemptible: false`, `emergency` cannot name it, clean poweroff only); the ensure/reconcile timers keep acting on the guest; templates (alias `sbam-rt-<hash>`) and certifying-run evidence stay operator-owned and are not read by `hostcap`. Shadow mode only until the human owner of the server approves a cutover (neither session can). Own scheduler and per-principal quotas stay: the guest is one reserve lease `cube-guest` (`--inner-mib` = guest RAM minus its own overhead); each sandbox is a lease `--parent cube-guest` (never charged to the host pool, can never exceed the parent's inner capacity, vanishes with the parent). Its gateway admission calls `acquire --parent ...` before create; a refusal is its own queue/429. Provisioning bursts are bounded by the parent, not by the host.
* **BAM**: containers grow without asking, so BAM keeps `floor_mib` fully protected (`borrowable` false) until a cheap observation point (the compose project cgroup) exists; `shadow` shows declared vs observed meanwhile.
* **Instant Shell / developer VMs** (answer from the developer-VM session, 2026-12-05: it owns neither CubeSandbox nor BAM; the VM's disk image, QEMU processes and monitor are shared by several sessions and are not to be restarted or reset for accounting; any cutover needs the USER's explicit approval, no session approves on the user's behalf): accounting for them is **read-only** (`shadow` from cgroup and process stats) and never preempts them; `devvm` stays `preemptible: false`. Optional later step: wrap the launcher: `hostcap.py run devvm 6144 --cpus 4 --wait 120 -- <qemu command>`; a refusal prints the reason and the queue position.
* **CI**: already integrated (controller `acquire --queue --ticket gh<job>`, `bind` implied by the unit, `release` on finish, `cancel` when GitHub drops the job).

## S1 adapter: observe-only (approved by the server owner 2026-12-05 for development and isolated testing; live attach needs an owner-approved window)
Each runtime owner implements **its own** adapter. `--observe` on `acquire`/`run`:
* records the lease (so CI admission sees the memory) and **never refuses, queues, delays or waits**; the message says what a governed admission would have decided;
* fails **open** for the observer: an unusable ledger directory or capacity config is reported on stdout and exits 0, so a broken ledger can never block a start;
* does not attach to, restart, throttle or limit anything: no guest is restarted just to attach accounting; a running guest is adopted from its existing pid/unit (`--pid`, identified by unit or exact command line, never by a loose `qemu-system` match);
* nested guests are charged once: the guest holds the host memory (`--inner-mib` = what its sandboxes may use); sandboxes are `--parent <guest id>` children and never touch the host pool.
Governed callers (CI) are the opposite: a ledger that is missing, not initialised for this boot, corrupt, from another boot, or **incomplete** (a runtime marked `"adapter": true` is observed using memory but holds no lease) refuses admission (exit 3 or 5). A missing or corrupt capacity config also refuses governed requests (exit 5).
Ledger runtime setup: group `digibull-capacity` (the CI controller user is a member; the server owner adds each adapter's user at activation), `/run/digibull/capacity` is `2775 root:digibull-capacity`, created every boot by `systemd-tmpfiles` (`/etc/tmpfiles.d/digibull-capacity.conf`), stamped for the boot by `hostcap-ledger-init.service` (before the controller) and healed every minute by `hostcap-ledger-init.timer`; after a `repair` it stays closed until an operator runs `hostcap.py init-ledger`. Isolated verification: `sudo ops/capacity/verify-ledger-lifecycle.sh` (27 checks, no reboot, nothing under the real `/run` or `/etc`).

## Shadow accounting, then isolated tests, then cutover (each step needs its owner)
1. `shadow` against the live runtime: read-only, no change to it. 2. An isolated copy of the ledger (`HOSTCAP_LEASE_DIR`) and config (`HOSTCAP_CONFIG`) exercised by the runtime's own test suite or a rehearsal VM (`ops/hosted/rehearsal-vm.sh` for the infra owner). 3. Live cutover of the launcher, separately authorised by the runtime's owner. Nothing in steps 1-2 touches an active production runtime.

## Security properties and limits
The ledger holds sizes, ids, unit names, pids: no secrets, tokens, templates or evidence. It is **not authenticated**: any member of the ledger group can free or forge a lease, so the group must contain only operators/runtimes trusted to cooperate (today: `sbam-ci-ctl` and the infra operator). It is advisory against a hostile process; kernel limits (slice `MemoryMax`, per-VM `MemoryMax`) are the enforcement. Preemption (`emergency --execute`) stops only units named in leases of `preemptible` runtimes.
