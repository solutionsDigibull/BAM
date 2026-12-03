# CubeSandbox on this server (shared KVM guest + access gateway)

Decision record: [ADR 0055](../adr/0055-shared-cubesandbox-host-and-gateway.md). Certification evidence rules:
[cubesandbox-certifying-tests.md](cubesandbox-certifying-tests.md).

## Architecture

```
 developer laptop ──tailnet──┐
 (SDK + token only)          ▼
                    gateway  100.114.192.63:23000 (API) / :23080 (data plane)
 hosted BAM worker ─────────► 172.20.3.1:23000 / :23080   (Docker bridge address)
                             │  hashed-token auth, owner ledger (sqlite), quotas, request rewriting
                             ▼  loopback only
 QEMU/KVM guest (OpenCloudOS 9.6, 4 vCPU / 8 GB)   API 13000→3000, proxy 28080→80
   └─ CubeSandbox dev-env: CubeAPI, CubeMaster, CubeProxy, microVMs
```

- The guest is a nested-KVM dev-env. Upstream calls dev-env non-production and does not support nested compute nodes;
  this is a known, accepted risk (ADR 0055). Bare-metal migration needs an XFS volume for `/data/cubelet` and a
  root install, which is an owner decision.
- Upstream CubeAPI/CubeProxy are bound to loopback. Only the gateway is reachable from the tailnet and the BAM bridge.
- Systemd units (installed from `ops/cubesandbox/`): `cubesandbox-guest` (VM lifecycle, started at boot, clean stop),
  `cubesandbox-gateway` (Restart=always), `cubesandbox-host.timer` (`ensure` every 15 min: heals guest, services,
  template), `cubesandbox-reconcile.timer` (every minute: kills sandboxes missing from the ledger or past TTL and
  frees quota). Configuration: `/etc/digibull/cubesandbox.env` (template in `ops/cubesandbox/cubesandbox.env.example`).

## Operations (`scripts/cubesandbox-host.sh`)

| Command | Purpose |
|---|---|
| `status` | guest, services, template alias and build hash |
| `ensure` | idempotent: start guest, install/repair CubeSandbox, build template if the runtime digest changed |
| `template [--force]` | rebuild and register the runtime template (copies the runtime image into the guest) |
| `rollback` | re-point the alias at the previous template id and write `template.pin`; `ensure` will not rebuild while pinned |
| `unpin` | remove the pin so the next `ensure` rebuilds the current template |
| `stop` / `start` | clean guest shutdown / start |

The template alias is `sbam-rt-<56 hex of the runtime image digest>`; the guest records the build hash in
`/etc/sbam-template` and the worker refuses a template whose hash differs from `TEMPLATE_BUILD_HASH`.
Current alias: see `/srv/data/cubesandbox/state/template.env`.

## Principals and tokens (never commit tokens)

```
python3 compose/sandbox-host/cube_keys.py add <name> developer   # prints the token once; only its SHA-256 is stored
python3 compose/sandbox-host/cube_keys.py list
python3 compose/sandbox-host/cube_keys.py revoke <name>          # rotate = revoke, then add
```

Keys file: `/srv/data/cubesandbox/secrets/keys.json` (0600, hashes only); the secrets directory is 0700.

| Role | Limits (defaults) | Notes |
|---|---|---|
| developer | 2 live, ≤900 s TTL, 1 vCPU, 1 GB | own sandboxes only (others return 404); no network rules, volumes; internet always off |
| service (BAM worker) | 6 live, ≤1800 s, 2 vCPU, 2 GB | may pass network allow-lists |
| admin | 6 live, ≤3600 s | sees all sandboxes |

A global cap (`CUBE_GW_MAX_LIVE_TOTAL`) protects BAM from developer load.

## Developer onboarding (no CubeSandbox install, no hosted BAM)

1. Join the tailnet. Ask the platform owner for a token (`cube_keys.py add <you> developer`), delivered privately.
2. `pip install cubesandbox==0.7.3`
3. Set:
   ```
   CUBE_API_URL=http://100.114.192.63:23000
   CUBE_API_KEY=<your token>
   CUBE_PROXY_NODE_IP=100.114.192.63
   CUBE_PROXY_PORT_HTTP=23080
   CUBE_TEMPLATE_ALIAS=<alias from template.env>
   ```
4. `python compose/sandbox-host/dev_smoke.py` — exit 0 means create, upload, run as `sbam` (uid 10001), read result,
   internet blocked, and cleanup all work. `DEV_JOB=my.py` runs your own code.

Developer runs are not certifying: only the hosted BAM worker in `SANDBOX_MODE=CUBESANDBOX` can certify.

## Recovery behaviour

- Gateway crash: systemd restarts it; the sqlite ledger keeps ownership and quota state.
- Guest crash or stop: the 15-minute `ensure` timer restarts it and CubeSandbox; `systemctl stop cubesandbox-guest`
  does a clean guest shutdown (TimeoutStopSec=300).
- Leaked sandboxes: the reconcile timer removes any sandbox not in the ledger (after a grace period) and any past TTL.
- Bad template: `cubesandbox-host.sh rollback`; the worker's build-hash check blocks mismatched templates.

## Verified on this host

Real worker container → gateway → microVM; developer path over the tailnet; two developers plus the worker running
concurrently with isolation (cross-owner 404); atomic quota under 8 parallel creates (exactly 2 admitted at limit 2);
template rollback with integrity guard; clean guest stop/start recovery; per-minute reconcile. Unit tests:
`server/tests/unit/test_cube_gateway.py` (25 tests).

## Known gaps (not claimed as done)

- **Egress evidence:** CubeEgress audit is empty without L7 policy rules and L3/L4 traffic is not logged, so
  `egress_collector.py` has no verified source. `sbam-worker-test` therefore stays out of `CUBESANDBOX` certifying
  mode; enabling it with an empty evidence file would weaken certification.
- E13.1 acceptance suite does not pass yet (its mock API fixture needs a hostname, not a bare IP).
- Full host reboot recovery has not been tested (reboots a shared server; needs the owner's go-ahead).
- No TLS on the gateway (tailnet/bridge only); tailnet ACLs restricting the gateway port need the tailnet owner.
- No Prometheus/Grafana integration; stress, cancellation and failure-injection suites not yet run.
- The one-click installer fetches the latest upstream release (unpinned).

## Failure table

| Symptom | Likely cause | Action |
|---|---|---|
| 401 from gateway | wrong/revoked token | re-issue with `cube_keys.py` |
| 429 quota | principal at `max_live` | wait for TTL or kill own sandboxes |
| create hangs/5xx | guest down | `cubesandbox-host.sh status`, then `ensure` |
| worker rejects template | build hash mismatch | `template --force`, or `rollback` |
| sandbox runs as root | `Authorization: Basic` stripped | gateway must pass it through (covered by tests) |
