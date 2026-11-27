# Sandbox: the CubeSandbox host and the local runner

Where Sub-Skill tests run (E13.2, [ADR 0023](../adr/0023-sandbox-adapter.md)). The worker on the `sbam-test` queue runs one
code attempt against one dataset in one sandbox and records a `sandbox_runs` row. This page is what an operator needs to
give a worker its sandbox, and what to do when tests stop running.

## Symptoms

- A Sub-Skill sits in **TESTING_BLOCKED** and the FDE sees the notification "Testing blocked". The build retried the sandbox
  stage three times; no correction was used. `retry` re-runs only the sandbox tests.
- A run row says `INFRA_ERROR` with an `infra_reason` (below). A row that says anything else (`IMPORT_ERROR`,
  `RUNTIME_ERROR`, `TIMEOUT`, `OOM`, `OUTPUT_SCHEMA_MISMATCH`, `ASSERTION_FAILED`, `EGRESS_BLOCKED`) is a verdict on the code
  and goes to the corrector: it is not this runbook.
- The test worker does not start and logs `SANDBOX_MISCONFIGURED` (exit 3).

## Impact

No Sub-Skill reaches certification while testing is blocked. Builds of other Sub-Skills continue up to the test stage and
wait there. Nothing is lost: the run, its evidence and the correction counter are intact.

## Configuration

The mode comes from the worker's environment and from nowhere else: no API or UI field can pick it. Empty means no sandbox.

| Variable | Used by | Meaning |
|---|---|---|
| `SANDBOX_MODE` | both | `CUBESANDBOX` (certifying) or `LOCAL_DOCKER_NONCERT` (laptops; refused when `SBAM_ENV` is not development, test or ci) |
| `CUBE_API_URL` | CubeSandbox | CubeAPI, e.g. `http://<netbird address>:3000` (control plane) |
| `CUBE_PROXY_NODE_IP`, `CUBE_PROXY_PORT_HTTP` | CubeSandbox | CubeProxy, port 80 (data plane: exec and file upload; the SDK uses plain HTTP) |
| `CUBE_SANDBOX_DOMAIN` | CubeSandbox | `cube.app` unless the host was installed with another domain |
| `CUBE_API_KEY` | CubeSandbox | only when the host enables authentication (it does not by default) |
| `SANDBOX_EGRESS_LOG_PATH` | CubeSandbox | the file of `EgressEvent` lines the host collector writes (required: no evidence, no certification) |
| `SANDBOX_EGRESS_URL`, `SANDBOX_EGRESS_TOKEN` | CubeSandbox | instead of the file, when the collector runs on another host: its read-only `GET <url>/egress/<vm_id>` and bearer token. Only a 200 is evidence; 401, 404, 409, 503, a timeout or a body that is not events is `EGRESS_LOG_UNAVAILABLE`. Use an address that survives a Wi-Fi change (the Docker gateway, not a LAN IP) |
| `SANDBOX_AGENT_URL`, `SANDBOX_AGENT_TOKEN` | local | the `sandbox-runner` agent (`make up PROFILES=sandbox-local`) |
| `SANDBOX_RUNTIME_DIGEST` | local agent | the digest the local runtime reports: `docker image inspect --format '{{.Id}}' skill-runtime:local`, the one `make runtime-registry` registers |
| `MOCK_API_URL`, `MOCK_API_IP`, `MOCK_CONTROL_TOKEN` | both | the mock API for networked sources; the IP must be an address that carries nothing else (CubeSandbox opens every port of an allowed address) |

A worker with `SANDBOX_MODE` set and something missing refuses to start and names the variable (never its value).

On a laptop, `make up PROFILES=sandbox-local` sets `SANDBOX_RUNTIME_DIGEST` for `sandbox-runner` from `skill-runtime:local` (unless you already set it in your shell) and then runs `make runtime-registry-load`, which registers that image in the running API container (no host uv or DB access; safe to repeat). If the image is not built yet it prints a hint: run `make runtime-registry` once, then `make up PROFILES=sandbox-local` again. A failed load does not fail `make up`; re-run `make runtime-registry-load` after fixing what it names.

## What the CubeSandbox host must provide

Written from the CubeSandbox source and the SDK. **None of it has been run against a real host**: the host acceptance suite
(#122, E13.1-T01..T09) proves it, and until that has run these are requirements, not facts.

1. **Reachability.** CubeAPI :3000 and CubeProxy :80 from the VMs' workers over Netbird (`vms-to-sandbox-api` in
   `compose/netbird/policies.json`; `python3 scripts/netbird_matrix.py` prints the matrix). The host initiates nothing.
2. **A template per runtime digest**, with the alias `sbam-rt-<first 56 hex of the skill-runtime digest>`, built
   `FROM skill-runtime@sha256:<digest>` plus `envd`. The adapter resolves the alias for the manifest's digest; no alias is
   `TEMPLATE_DIGEST_MISMATCH`.
3. **`/etc/sbam-runtime`** in the template holds the full base digest. The adapter reads it as root and compares it with the
   manifest's; a re-pointed alias is caught here.
4. **The unprivileged user `sbam` (uid 10001)**. Tests run as it, never as root. Files the platform writes (`/etc/hosts`) are
   written as root.
5. **`/opt/sbam/harness`** holds the runner and its vendored packages, root-owned and read-only. `compose/docker/sandbox-runner.Dockerfile`
   shows the build stage (`compose/sandbox-runner/harness/stage.py`); the template needs the same copy. `files.txt` there is the exact import
   closure; a unit test fails when it drifts.
6. **PostgreSQL 16 and `sbam-pg-start`** (already in `skill-runtime`).
7. **Size.** The SDK cannot set CPU or memory; the template does. The adapter reads the VM's size after creating it and refuses
   (and destroys) a VM bigger than the run's limits (1 vCPU, 1 GiB by default).
8. **Egress evidence.** CubeSandbox's audit log (`/data/log/cube-egress/access.jsonl`) covers HTTP and HTTPS only and carries
   the VM's IP, not its id; connections dropped at L3/L4 are not in it. The host collector joins that log with the VM's address and
   with what it captures on the VM's tap device, and writes one `sandbox/egress_event` line per attempt to `SANDBOX_EGRESS_LOG_PATH`.
   The worker only reads that file. Without it a certifying run ends `EGRESS_LOG_UNAVAILABLE`.
9. **Allowlisted names.** An egress entry is `host:port`; the adapter resolves each name and refuses a non-public answer
   (`EGRESS_BLOCKED`). A rebind after that check can only be ruled out on the host (E13.1-T06).

## Diagnosis

```sql
-- the newest runs of a Sub-Skill's attempt, with why
SELECT run_no, mode, status, failure_category, infra_reason, vm_id, started_at, finished_at
FROM sbam.sandbox_runs WHERE code_attempt_id = '<attempt>' ORDER BY run_no;
```

The logs of a run: `GET /api/v1/projects/{p}/workflows/{w}/sandbox-runs/{run}/logs` (302 to a signed attachment). `summary`
on the row lists each case's verdict, never what the code printed.

| `infra_reason` | Means | Look at |
|---|---|---|
| `NOT_CONFIGURED` | the worker has no sandbox mode or host settings | the worker's environment (above) |
| `HOST_UNREACHABLE` | CubeAPI, CubeProxy or the agent did not answer | Netbird policy and peers, the host's services, `make logs s=worker-test` |
| `TEMPLATE_DIGEST_MISMATCH` | no template for this runtime digest, or the VM runs another | the host's template list; `/etc/sbam-runtime` in the template |
| `VM_CREATE_FAILED` | the host refused or the template is too big for the limits | CubeAPI logs; the template's CPU and memory |
| `RUNNER_FAILED` | the runner died or wrote nothing usable (also code calling `os._exit`, #625) | the run's logs; `exit_code` on the row |
| `DATASET_INVALID` | a seed statement failed, or a data file name is not a file name | fix or regenerate the dataset (E13.4); not a host problem |
| `INPUT_MISMATCH` | a gate did not pass for this bundle, or the schema is not the manifest's | the gate rows; rebuild |
| `HASH_MISMATCH` | an input changed after the gates: **a security event**, `alert=security` in the worker log | who touched storage; do not retry blindly |
| `EGRESS_LOG_UNAVAILABLE` | the evidence file is missing or unreadable, or the HTTP service answered anything but 200 | the collector, `SANDBOX_EGRESS_LOG_PATH` / `SANDBOX_EGRESS_URL` and its token |
| `SUPERSEDED` | a retry took over a stalled run | normal after a worker restart |
| `CANCELLED` | the activity was cancelled (deploy drain, `cancel` signal) | normal |

A VM that was not destroyed logs `a sandbox VM was not destroyed` (`alert=operator`) with its `vm_id`. The reaper (every five
minutes, `reap-sandbox-vms` Temporal Schedule on `sbam-test`) destroys VMs that carry our run tag and environment and are older
than their own TTL plus five minutes, and logs each one.

## Fix

- Configuration: set the variable, restart `worker-test`. The self-check names what is missing.
- Host down: bring it back; the FDE's `retry` (or the next build) resumes. Nothing needs to be re-run by hand.
- A leaked VM the reaper cannot destroy: destroy it through CubeAPI (`DELETE /sandboxes/<vm_id>`), then check `failed` in the reaper's log line.
- `HASH_MISMATCH`: treat as an incident. The bundle, `schema.sql` or the dataset was changed in storage after it was recorded.

## Verification

- `make up PROFILES=sandbox-local` and a build run end to end on a laptop (results stay `LOCAL_DOCKER_NONCERT`).
- `uv run pytest -m integration tests/integration/test_e13_2_runner_container.py tests/integration/test_e13_2_activity_stack.py`
  runs the hardened runner container, the real stage and Postgres (needs Docker and `skill-runtime:local`).
- On the host: the acceptance suite of #122. A certifying run is one whose row says `CUBESANDBOX`; the certification checklist
  refuses every other.

## Escalation

Platform owner (D3). A run that certifies on a host that was not accepted is a certification defect: stop certifying and open
an issue with the run id.

## Building and registering the template (WG-1, #749)

The host needs one template per `skill-runtime` digest, with the alias `sbam-rt-<first 56 hex of the digest>`.
`scripts/sandbox-template.sh` does it in one step, **on the host**, from a checkout:

```bash
scripts/sandbox-template.sh                                   # the local skill-runtime:local image
scripts/sandbox-template.sh --runtime-image skill-runtime@sha256:<digest>
scripts/sandbox-template.sh --force                           # rebuild and re-register
```

What it does: reads the digest the manifests record (the registry digest of a pinned image, or the image id of a
local build), builds `compose/docker/sandbox-template.Dockerfile` from a small context (the runtime image, the staged
in-VM runner and the pinned `envd`), writes the full digest to `/etc/sbam-runtime`, pushes the image to the host's
plain-HTTP registry (`127.0.0.1:5000`) and runs `cubemastercli tpl create-from-image` with `--alias`. It does nothing
when a READY template already carries the alias **and** was built from this checkout's template build hash (below). A
rebuild makes a new template and the alias **moves** to it, so an alias always names exactly one template. It needs
`docker`, `cubemastercli` and `python3` on the host.

The registry must be reachable by CubeMaster: `docker run -d --name sbam-registry --restart=always -p 127.0.0.1:5000:5000 registry:2`.
The digest in the manifests is `docker image inspect --format '{{.Id}}' skill-runtime:local` on a laptop build; a
template for any other digest is never used (`TEMPLATE_DIGEST_MISMATCH`).

Check it: create a sandbox from the alias and read `/etc/sbam-runtime`. The adapter does this on every run and stops the
run when the digest differs.

### The template build hash (#122)

The alias names the runtime digest only. A template also holds the in-VM harness (`/opt/sbam/harness`, staged from
`compose/sandbox-runner/harness`), `envd`/`tini` from the pinned CubeSandbox base and the layout the template Dockerfile
makes. Any of those can change while the digest does not, so each template also carries a **build hash**:

| What | Where |
|---|---|
| Hashed | `compose/docker/sandbox-template.Dockerfile`, the base image's `@sha256:` digest, and every path and byte of the staged harness (`stage.py` over `files.txt`, the stand-ins, `run_cases.py`, `child_server.py`) |
| Computed by | `python3 scripts/sandbox_template_hash.py hash` (standard library only, LF-normalised) |
| Baked into the template | `/etc/sbam-template` (read-only) and the image label `org.sbam.template-hash` |
| Expected by the worker | `TEMPLATE_BUILD_HASH` in `server/workers/sbam_workers/sandbox/template_build.py`, a generated constant (the worker image does not carry the harness) |

- **The worker** reads `/etc/sbam-template` in every new VM. Another hash, or no file, is `TEMPLATE_DIGEST_MISMATCH`: the VM
  is destroyed before anything runs in it, and the Sub-Skill parks in TESTING_BLOCKED (an infrastructure error, never a
  correction).
- **The script** reads the label of `127.0.0.1:5000/sbam/skill-runtime-vm:<full digest hex>`, a tag it moves to the image the
  alias points at only after `create-from-image` succeeded. A READY template whose recorded hash differs, or that records
  none, is rebuilt and the alias moves. `--force` still rebuilds unconditionally.
- **Old templates.** A template built before #122 has no `/etc/sbam-template`: every run on it ends
  `TEMPLATE_DIGEST_MISMATCH` ("built before #122") until `scripts/sandbox-template.sh` is run once on the host. Run it as
  part of deploying any worker that contains this change.
- **Changing the harness, the base pin or the template Dockerfile:** run `python scripts/sandbox_template_hash.py update`
  and commit the new constant (`tests/unit/test_122_template_build_hash.py` fails until you do), then rerun
  `scripts/sandbox-template.sh` on every host when that worker is deployed.
- `CUBE_BASE_IMAGE` may point at a mirror of the **same digest** (same hash). A different digest or an unpinned tag is a
  different hash, which the worker refuses.
- The template's size (`TEMPLATE_CPU_MILLI`, `TEMPLATE_MEMORY_MB`) is not part of the hash; the adapter already refuses a VM
  larger than the run's limits.

## Running the E13.1 host acceptance suite

`server/tests/integration/test_e13_1_cubesandbox_host.py` holds E13.1-T01..T04 and T06..T09 against the real adapter, the
real egress reader and the real reaper. It skips unless `SANDBOX_MODE=CUBESANDBOX`; once that is set, a missing setting or a
wrong answer **fails**. It needs the template for the digest built (above) and the egress collector running; the Compose
stack is not needed. On the host, from a checkout, with the variables in the environment (values from your own `.env`,
never pasted into an issue):

```bash
cd server && SANDBOX_MODE=CUBESANDBOX CUBE_API_URL=... CUBE_PROXY_NODE_IP=...   SANDBOX_EGRESS_URL=... SANDBOX_EGRESS_TOKEN=... SBAM_CUBE_RUNTIME_DIGEST=sha256:<64 hex>   MOCK_API_URL=http://sbam-mock-api:<port> MOCK_API_IP=<dedicated ip> SBAM_CUBE_HOST_IP=<host lan ip>   uv run pytest -m integration -rA -s -v tests/integration/test_e13_1_cubesandbox_host.py 2>&1 | tee e13-1-host-run.txt
```

Optional: `CUBE_PROXY_PORT_HTTP`, `CUBE_SANDBOX_DOMAIN`, `CUBE_API_KEY`, `SANDBOX_EGRESS_LOG_PATH` instead of the URL and
token, and `SBAM_E13_1_BLOCKED_TARGET` (a public `ip:port` off the allowlist; default `1.1.1.1:80`). Each case prints one
`E13.1-Tnn vm=...` line with its measurements; paste those lines into the PR or the issue.

| Case | What it shows |
|---|---|
| T01 | create from `sbam-rt-<56 hex>`, `/etc/sbam-runtime` equals the digest, `/etc/sbam-template` is current, tests run as uid 10001, destroy (idempotent) |
| T02 | the mock API is reachable and the collector logs ALLOW for it |
| T03 | a public host off the allowlist is refused, logged BLOCK, and BLOCK evidence classifies as `EGRESS_BLOCKED` |
| T04 | `169.254.169.254` and the host's own IP (CubeAPI, CubeProxy and SSH ports) are refused |
| T06 | a name that answers a private address is refused by the planner, and the VM resolves only its pinned names (no DNS to rebind) |
| T07 | an unknown digest and a template from another build hash are `TEMPLATE_DIGEST_MISMATCH`; the refused VM is destroyed |
| T08 | the reaper leaves a VM younger than TTL + grace and destroys it after (judged at that moment, not by waiting); the schedule runs every 5 minutes |
| T09 | 2 GiB in a 1 GiB VM does not succeed, the harness's own cap reports `OOM`, and the VM and host keep working |

**T05 (manual): the host API is not reachable from outside the policy.** From a machine that is *not* on the host's
Netbird policy (or, without Netbird, from another machine on the LAN):

```bash
curl -m 5 -sS http://<host ip>:3000/  ; echo "exit=$?"      # CubeAPI: must time out or be refused
curl -m 5 -sS http://<host ip>:80/    ; echo "exit=$?"      # CubeProxy: must time out or be refused
```

Then repeat from a peer that the policy allows: both must answer. Record both outputs (no tokens) in the PR. The host's own
firewall rules (`sudo iptables -S`, `sudo nft list ruleset`) go with it.

## A development host on WSL2 (not for certification)

A WSL2 Ubuntu 24.04 distro with nested virtualization (`/dev/kvm`) runs CubeSandbox well enough to develop the adapter. It
is **not** the production host and nothing certified on it counts as production-certified. What it needs, learned the hard way:

| Need | Why |
|---|---|
| systemd on (`/etc/wsl.conf`: `[boot] systemd=true`) | CubeSandbox installs systemd units |
| bpffs mounted (`/etc/fstab`: `bpffs /sys/fs/bpf bpf defaults 0 0`) | Cubelet pins eBPF maps there |
| An XFS filesystem at `/data/cubelet` (a loop file such as `/var/lib/cubelet-xfs.img` mounted via `/etc/fstab`) | Cubelet refuses any other filesystem |
| `iptables` and Docker installed inside the distro | the egress rules and MySQL, Redis and MinIO containers need them |
| **A long-lived session**, for example `wsl.exe -d Ubuntu-24.04 --user root -e sleep infinity` | WSL stops a distro with no session even when its services run, which takes the sandbox host down mid-run |
| Free ports | WSL2 shares one network between distros, so CubeAPI cannot use 3000 (the web app) and the egress service needs 8443. The dev install runs CubeAPI on **13000** |
| The runtime image inside the distro's Docker (`docker save skill-runtime:local \| wsl.exe -d Ubuntu-24.04 -u root docker load`) | the image id is kept, so the alias still matches the manifests |

From a Docker Desktop container the control plane answers at `http://host.docker.internal:13000`. The `worker-test` service
sits on an internal network with no route out, so a development override must attach it to an edge network and set the
`CUBE_*` variables (names only in `compose/.env.example`; the values belong in your own `.env`).

If a run ends `INFRA_ERROR` and the host answers `template has no ready replica`, the distro was restarting: wait until
`systemctl list-units 'cube-sandbox*'` shows every unit active, then retry. An infrastructure error never spends a correction.
