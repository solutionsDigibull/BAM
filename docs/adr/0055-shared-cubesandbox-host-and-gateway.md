# 0055 — One shared CubeSandbox host behind an access gateway

- Status: Accepted
- Scope: for the current host (refined by [0056](0056-cubesandbox-testing-server-evaluation.md)); the deployment model (decision 1) has an open migration, see Consequences
- Date: 2026-12-03
- Related: [0023](0023-sandbox-adapter.md), [0026](0026-generated-code-threat-model.md),
  [sandbox-host runbook](../runbooks/sandbox-host.md), [cubesandbox-local-host runbook](../runbooks/cubesandbox-local-host.md)

## Context

Hosted BAM, and each developer on their own laptop, must run code in real CubeSandbox microVMs without
installing CubeSandbox locally. Facts read from the upstream source at commit `fea5e749` and verified on this host:

- **No tenancy upstream.** CubeAPI accepts every request when `AUTH_CALLBACK_URL` is unset; CubeMaster (8089),
  CubeAPI (3000) and CubeProxy bind `0.0.0.0` by default and "most management endpoints have no authentication or
  TLS" (upstream `network-hardening.md`). CubeProxy routes `<port>-<sandboxID>.<domain>` to any sandbox, so a sandbox
  id is a bearer capability. There are no per-user quotas; QoS covers network and block I/O per sandbox only.
- **Create and read responses carry `envdAccessToken` and `trafficAccessToken`.**
- **envd takes the run-as user from `Authorization: Basic`** on the data plane. Dropping that header runs commands as root.
- **Upstream's supported production model is bare metal.** The dev-env is marked "do not use for real workloads" and
  nested virtualization is "not supported" for compute nodes. Bare-metal install also needs `/data/cubelet` on XFS
  (this host's `/srv` is ext4 on LVM with 2.6 GB free in the volume group) and installs CubeNet/TPROXY rules into the
  host network namespace that BAM's nftables and Docker already use.
- **CubeEgress audits only traffic that reaches its L7 proxy under a policy rule** (`audit: metadata|full`). With no
  policy loaded, `access.jsonl` stays empty, and plain `allow_out` rules are enforced at L3/L4 and not logged.
- The host firewall accepts everything from `tailscale0` and from every Docker bridge, and the tailnet has devices
  that are not ours.

## Decision

1. **Keep CubeSandbox inside the QEMU/KVM guest for now** (the nested dev-env model of the spike). It isolates CubeSandbox's
   network rules from BAM's host firewall, is reversible, and already works. This is a deliberate trade against
   upstream's production model, not an endorsement of it; the migration is described under Consequences.
2. **CubeAPI and CubeProxy stay on loopback.** The only network entry is `compose/sandbox-host/cube_gateway.py`, bound
   to the tailnet address (developers) and the BAM internal bridge gateway (hosted BAM): control plane :23000, data
   plane :23080. A custom gateway is justified because upstream offers a callback hook but no keys, ownership or quotas.
3. **The gateway enforces, for every request on both planes:** authentication (Bearer or `X-API-Key`; only SHA-256
   digests are stored, in a 0600 keys file outside Git); ownership from a ledger the gateway writes itself (another
   caller's sandbox is **404**, never 403); atomic per-principal and global quotas (a slot is reserved before the
   upstream call, so concurrent creates cannot exceed it); a request policy (developers cannot set `network`,
   `volumeMounts`, internet access, fork, snapshot or rollback; TTL, vCPU and memory are capped; the owner tag is
   written by the gateway); and removal of our credential from upstream requests while `Authorization: Basic` passes.
4. **Roles:** `developer` (own sandboxes, no network rules), `service` (hosted BAM: may pass the egress allow-list the
   planner computed), `admin` (everything). One token per principal; revoke and re-issue to rotate.
5. **Templates are built, verified and registered by `scripts/cubesandbox-host.sh template`** through the existing
   `sandbox-template.sh` (alias = runtime digest, build hash baked in `/etc/sbam-template` and checked by the worker on
   every VM). `rollback` moves the alias to the previous build and pins it; `unpin` resumes builds. Old builds are kept.
6. **Recovery by systemd, not by hand:** `cubesandbox-guest.service` boots the guest and powers it off cleanly on stop
   (never kills QEMU); `cubesandbox-gateway.service` restarts always; `cubesandbox-host.timer` runs the idempotent `ensure`
   every 15 minutes; `cubesandbox-reconcile.timer` runs every minute to forget vanished sandboxes, kill expired ones and
   kill ownerless ones that outlive a grace period.
7. **Certifying mode stays off until real egress evidence exists.** Pointing the worker at an empty evidence file would turn
   "nothing captured" into "nothing attempted" and let a run that tried the network certify. `SANDBOX_MODE` on
   `sbam-worker-test` is not changed by this ADR.

## Consequences

- Developers need the SDK and a token only. Their sandboxes cannot see each other's, and a full neighbour cannot starve them.
- Plain HTTP between a client and the gateway: the tailnet is WireGuard-encrypted and the BAM bridge is host-local, but a
  token crosses the bridge in clear. TLS on the gateway is a follow-up.
- Any device on the tailnet can reach the gateway ports; the token is the only gate. A tailnet ACL limiting the ports
  needs the tailnet owner.
- **Open: egress evidence (WG-14, #762).** Needed: CubeEgress policy rules with `audit` for allow-listed destinations, a
  VM-address map, and a tap capture of blocked L3/L4 attempts, then `compose/sandbox-host/egress_collector.py` wired in.
  Its field names are still a guess until a real log line exists.
- **Open: migrate to bare metal** (upstream's production model) by creating an XFS volume for `/data/cubelet` and installing
  the one-click package on the host, after checking its network rules against BAM's nftables. The gateway, keys, ledger and
  template tooling are unchanged by that move; only `CUBE_GW_*_UPSTREAM` and the guest service change.
- Single node: no HA. A host reboot loses running sandboxes (they are short-lived and the reconcile timer clears the ledger).
