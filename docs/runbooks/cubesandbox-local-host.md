# CubeSandbox on this server (shared KVM guest + access gateway + egress evidence)

Decisions: [ADR 0055](../adr/0055-shared-cubesandbox-host-and-gateway.md) (design) and
[ADR 0056](../adr/0056-cubesandbox-testing-server-evaluation.md) (measurements, alternatives, what each tier needs).
Certification evidence rules: [cubesandbox-certifying-tests.md](cubesandbox-certifying-tests.md).
Reboot plan and readiness: [cubesandbox-reboot-recovery.md](cubesandbox-reboot-recovery.md).

## Architecture

```
 developer laptop ──tailnet──┐                         hosted BAM worker-test (SANDBOX_MODE=CUBESANDBOX)
 (SDK + token only)          ▼                           │ CUBE_API_URL=http://172.20.3.1:23000
                    gateway  100.114.192.63:23000/23080 ◄┘ SANDBOX_EGRESS_URL=http://172.20.3.1:23090
                    (also 172.20.3.1:23000/23080)         │
   hashed-token auth · owner ledger (sqlite) · quotas · request rewriting · /metrics
                             │ loopback only                       egress evidence service 172.20.3.1:23090
                             ▼                                      (tcpdump on sandbox taps + hypervisor log)
 QEMU/KVM guest (OpenCloudOS 9.6, 4 vCPU / 8 GB) ── CubeAPI :13000, CubeProxy :28080 on 127.0.0.1 only
   └─ CubeSandbox dev-env: CubeMaster, Cubelet, eBPF tap policy, microVMs (nested KVM, ~6 % CPU overhead)
```

Upstream CubeAPI/CubeProxy/web/ssh are bound to loopback; only the gateway and the evidence service are reachable, and the evidence
service only on the BAM bridge. Nested KVM is accepted for testing (measured, ADR 0056 decision 4).

## Deployment (reproducible, with rollback)

```
sudo ops/cubesandbox/install.sh            # install this checkout's programs as an immutable release and activate it
sudo ops/cubesandbox/install.sh --check    # what would change
sudo ops/cubesandbox/install.sh --rollback # previous release (gateway, evidence service, canary, tools)
```

Releases live in `/opt/digibull/cubesandbox/releases/<id>` (id = hash of the files; the newest 5 are kept), `current` is an atomic link, so a
git branch switch cannot change what runs. The installer creates `/etc/digibull/cubesandbox.env` from the example only if it is missing and never touches secrets.
The guest and `ensure` units run `scripts/cubesandbox-host.sh` from the BAM checkout (a template build needs the repo): keep it on the deployed revision.

| Unit | Role |
|---|---|
| `cubesandbox-guest` | the KVM guest; boots at startup, clean poweroff on stop (`TimeoutStopSec=300`) |
| `cubesandbox-gateway` | the access gateway (Restart=always) |
| `cubesandbox-egress` | per-run egress evidence (Restart=always) |
| `cubesandbox-host.timer` | `ensure` every 15 min: heals guest, services, template |
| `cubesandbox-reconcile.timer` | every minute: removes sandboxes missing from the ledger or past TTL, frees quota |
| `cubesandbox-canary.timer` | every 10 min: a probing sandbox must yield BLOCK/ALLOW evidence, a clean one an empty 200 |

## Operations (`scripts/cubesandbox-host.sh`)

`status` · `ensure` · `template [--force]` · `rollback [ID]` · `unpin` · `start`/`stop` · `install` · `bootstrap`.
`--channel NAME --image REF` (with `template`, `rollback`, `unpin`) manages a second, independent runtime with its own state and pin files, so it never
rebuilds, pins or rolls back the channel hosted BAM runs on. A template alias is `sbam-rt-<56 hex of the runtime digest>`; the guest records the build
hash in `/etc/sbam-template` and the worker refuses a mismatch. Current alias: `/srv/data/cubesandbox/state/template.env`.
Developers cannot register templates; a template for a changed runtime is an operator build (`template --channel <name> --image <ref>`, ~16 s). A change to
harness code under an *unchanged* runtime digest would reuse the alias (ADR 0056 decision 6: open follow-up).

## Principals and tokens (never commit tokens)

```
python3 compose/sandbox-host/cube_keys.py add <name> developer   # prints the token once; only its SHA-256 is stored
python3 compose/sandbox-host/cube_keys.py list
python3 compose/sandbox-host/cube_keys.py revoke <name>          # takes effect on the next request: no restart
```

Keys file `/srv/data/cubesandbox/secrets/keys.json` (0600, hashes only), directory 0700. The gateway re-reads it when it changes.

| Role | Defaults | Notes |
|---|---|---|
| developer | 2 live, ≤900 s TTL, 1 vCPU, 1 GB | own sandboxes only (others get 404); no network rules, volumes, fork, snapshot; internet always off |
| service (BAM worker, canary) | 6 live, ≤1800 s, 2 vCPU, 2 GB | may pass `allow_out`: public IPv4 CIDRs only, ≤32; private/host/tailnet/link-local refused unless listed in `CUBE_GW_ALLOWED_PRIVATE` |
| admin | 6 live, ≤3600 s | sees all sandboxes; the only role for L7 `rules`, templates, metrics |

**Capacity (measured):** CubeMaster admits 8 one-vCPU/1 GiB sandboxes and refuses the 9th. `CUBE_GW_MAX_LIVE_TOTAL=8`; developers and admins share
`CUBE_GW_MAX_LIVE_SHARED=4`, so BAM always keeps four. Eight CPU-bound sandboxes run at ~x2 wall time on the 4 vCPU guest, four at full speed.
To raise capacity, raise `CUBE_VM_CPUS`/`CUBE_VM_MEMORY_MB` and the two limits together.

## Egress evidence

`GET http://172.20.3.1:23090/egress/<vm_id>` (bearer token `secrets/egress-reader.token`) returns one `EgressEvent` per flow the VM started:
`BLOCK` (`RESET_BY_POLICY`, `NOT_FORWARDED`), `ALLOW` (`FORWARDED`), `UNKNOWN` (`AMBIGUOUS_FORWARD`). `200` only if capture was continuous from before the VM
started; `409` partial, `404` never seen, `503` down or capture output not understood. The worker turns every non-200 into `EGRESS_LOG_UNAVAILABLE`.
`/healthz` reports `up taps_seen=N`. The hosted `worker-test` reads it with `SANDBOX_EGRESS_URL` and `SANDBOX_EGRESS_TOKEN` (values in the untracked `compose/.env`).

## Developer onboarding (no CubeSandbox install, no hosted BAM)

1. Join the tailnet (the tailnet owner invites you). The platform owner runs `cube_keys.py add <you> developer` and sends the token privately.
2. `pip install cubesandbox==0.7.3`
3. Set `CUBE_API_URL=http://100.114.192.63:23000`, `CUBE_API_KEY=<token>`, `CUBE_PROXY_NODE_IP=100.114.192.63`, `CUBE_PROXY_PORT_HTTP=23080`,
   `CUBE_TEMPLATE_ALIAS=<alias from template.env>`.
4. `python compose/sandbox-host/dev_smoke.py` — exit 0: create, upload, run as `sbam` (uid 10001), read the result, internet blocked, cleanup.
   `DEV_JOB=my.py` runs your own code. Developer runs never certify; only the hosted worker in `SANDBOX_MODE=CUBESANDBOX` does.

## Tests and how to run them

| What | Command | Last result (2026-12-04) |
|---|---|---|
| Gateway + egress service units | `cd server && uv run pytest tests/unit/test_cube_gateway.py tests/unit/test_cube_egress_service.py` | 66 passed |
| Live gateway security (auth, 404 ownership, policy, path spellings, quota bypass, revocation, exposure) | `compose/sandbox-host/security_check.py` (env in its docstring) | 36/36 |
| Live load, cancel, TTL, exhaustion | `compose/sandbox-host/loadtest.py ramp|cancel|ttl|exhaust` | ramp 8 jobs x2.04, BAM canary 0.37 s under developer saturation; cancel, TTL and exhaustion pass |
| E13.1 host acceptance | `cd server && uv run pytest -m integration tests/integration/test_e13_1_cubesandbox_host.py` with the `SANDBOX_*`, `CUBE_*`, `MOCK_API_URL=http://sbam-mock-api:8090`, `MOCK_API_IP=172.20.3.5`, `SBAM_CUBE_HOST_IP=100.114.192.63` settings | 8 passed (T05 is manual) |
| End-to-end canary | `systemctl start cubesandbox-canary` | ok in ~5 s; fails when the evidence service is stopped |
| E13.6-T02 / E14.1-T01 certifying run | `tests/integration/test_e13_6_e14_1_cubesandbox.py` | **2 failed**: not the host. All cases pass in the VM; the judge rejects the fixture's `jwt_token: None` output (ADR 0056) |

Failure injection done: gateway restart with a running sandbox, capture stream killed mid-run, guest restart (37 s to healthy), upstream down (unit), evidence service stopped (canary).
Not yet done: the full host reboot (see the reboot runbook).

## Known gaps (not claimed as done)

- Full host reboot test: prepared, needs a person (a LUKS volume holding OpenBao needs a passphrase; other users' VMs run on this host).
- Tailnet ACL and HTTPS certificates need the tailnet owner; until then any tailnet member reaches every non-loopback listener of this host.
- E13.6-T02/E14.1-T01 need their own issue (bundle fixture versus the current judge).
- Alias does not include the build hash: harness-only template variants are not isolated (ADR 0056 decision 6).
- Scraping `/metrics` needs a job in the shared Prometheus, which is not this repo's.
- The one-click installer fetches the latest upstream release (unpinned); the guest image is checksum-verified.
- Egress verdicts are inferred from forwarding, not read from the policy engine (ADR 0056 decision 1).

## Failure table

| Symptom | Likely cause | Action |
|---|---|---|
| 401 from the gateway | wrong/revoked token | re-issue with `cube_keys.py` |
| 429 | per-principal quota, shared pool or cluster capacity | wait for TTL, or kill your own sandboxes |
| 400 `reaches a private or host range` | `allow_out` names a private address | use a public CIDR or list the exception in `CUBE_GW_ALLOWED_PRIVATE` |
| create hangs/5xx | guest down | `cubesandbox-host.sh status`, then `ensure` |
| run ends `EGRESS_LOG_UNAVAILABLE` | evidence 409/404/503 | `curl …/healthz`; start a new sandbox after the service is up |
| canary fails | evidence or policy broken | `journalctl -u cubesandbox-canary`, `-u cubesandbox-egress` |
| worker rejects template | build hash mismatch | `template --force`, or `rollback` |
| sandbox runs as root | `Authorization: Basic` stripped | the gateway must pass it through (covered by tests) |
