# Second physical server: design, simulation status, failure behaviour

Principle: every node is autonomous and pulls work; nothing is pushed to a node, so there is no remote execution, no shared lease store and no cluster scheduler. Kubernetes/Nomad are not justified: one controller process, one ledger and GitHub's own queue per node cover the measured needs.

| Concern | Design | Status |
|---|---|---|
| Node identity | `CI_NODE_ID` (default hostname, sanitised, <= 20 chars) is part of every runner name `sbam-ci-<node>-<job>`; status.json carries `node`; hostcap config/ledger are per node | implemented, unit-tested |
| Capability discovery | `hostcap.py detect` (RAM, threads, kvm, nested-virt, cgroup v2, PSI, io scheduler); `acquire --require kvm,...` exit 4 when the node lacks one; controller requires `kvm` | implemented, unit-tested |
| Placement | pull model: each controller admits the queued jobs it can fit; GitHub label decides which pool may serve a job (profile labels, plus a node/capability label such as `sbam-ci-gpu` on the node that has it) | implemented (labels), simulated |
| Double start of one job | both nodes may mint a runner for the same queued job; GitHub gives the job to ONE runner; the other controller sees the job running on a different runner (`GET /actions/jobs/{id}`, after 30 s, then every 30 s while unconfirmed) and stops its VM and deletes its runner (`lost-race`) | implemented; two-controller simulation passes; costs one idle VM for <= ~60 s |
| Lease ownership / fencing | leases are node-local (ledger in `/run/digibull/capacity` on that node) and bound to a unit or pid of that node (pid stored with kernel start time); no lease crosses nodes, so there is no split brain to fence; a runner's registration is deleted only by the node whose name prefix it carries | implemented |
| Health | `status.json` (time, node, running, queued, held, draining, counters) -> metrics textfile; a node whose status is older than 3 polls is unhealthy; GitHub shows its runners offline | implemented |
| Draining | `touch state/PAUSE`: no new VMs, running jobs finish (their VMs are capped by `RuntimeMaxSec`); then stop the controller | implemented |
| Network partition from GitHub | no new jobs are fetched; running VMs finish or are killed by their time cap; offline registrations are swept after recovery by the node that owns them; leases are reaped by liveness | behaviour per design and the existing backoff tests; not run on two physical nodes |
| Node crash | its VMs die with it; GitHub marks the jobs failed (runner lost) and they are re-run by whichever node (or hosted fallback) picks them up; stale runners are swept by the node on restart | design; not exercised on hardware |
| Rollout of node 2 | install the same release, own PAT, own `capacity.json` from `hostcap.py init`, own golden image; `acceptance.sh` + `acceptance_github.py` pass on it; run both, then PAUSE node 1 | procedure in the integration plan |

**Simulation vs reality.** Simulated: a second controller with its own ledger, helper and node id against one fake GitHub (`test_two_nodes_sharing_one_github_queue_converge_on_one_runner_per_job`). Not verified: real GitHub assignment races, network partitions, a second kernel/hardware profile, time skew. Physical multi-node verification requires the second server.
