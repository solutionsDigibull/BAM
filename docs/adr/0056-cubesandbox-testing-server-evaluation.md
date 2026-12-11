# 0056 — CubeSandbox on the shared testing server: what was measured, what is needed where

- Status: Accepted
- Scope: for the testing server. Each decision says what staging and production would add.
- Date: 2026-12-04
- Related: [0023](0023-sandbox-adapter.md), [0055](0055-shared-cubesandbox-host-and-gateway.md),
  [local-host runbook](../runbooks/cubesandbox-local-host.md), [reboot runbook](../runbooks/cubesandbox-reboot-recovery.md)

Every number below was measured on this host (Intel i9-10900K, 20 threads, 64 GB; the CubeSandbox guest has 4 vCPU and
8 GB) on 2026-12-03/04, by the tools named in the last column of the evidence table. Where something could not be
measured it says so. **Tier** means: **T** needed for the shared testing server, **S** recommended for staging,
**P** required only for production.

## Evidence table

| Claim | Evidence | Tool |
|---|---|---|
| A sandbox's egress is visible and attributable per run | 4 flows of one probing VM came back with the right verdicts; a clean VM came back as an empty 200 | `egress_service.py`, `egress_live.py` run |
| E13.1 host acceptance passes with that evidence | 8 passed (T01–T04, T06–T09; T05 is a manual network check) | `test_e13_1_cubesandbox_host.py` |
| Gateway policy and isolation hold on the live host | 36/36 checks | `security_check.py` |
| Admission capacity is 8 one-vCPU/1 GiB sandboxes | `cubemastercli listinventory`: CPU 8, memory 8642 MB; the 9th create was refused `no more resource` | `loadtest.py ramp` |
| Nested KVM costs about 6 % CPU for this workload | 40 M loop steps: 4.8 s in the runtime container on the host, 5.1 s in a microVM | `loadtest.py ramp` baseline |
| Guest restart recovers in 37 s | `systemctl restart cubesandbox-guest` to healthy CubeAPI and egress service | measured by hand |
| Eight concurrent CPU-bound sandboxes run at x2.04 wall time | solo 5.1 s, eight at once 10.4 s median (8 jobs on 4 vCPU) | `loadtest.py ramp --bam 4 --dev 2` |

## Decision 1 — Egress enforcement and per-run evidence

**Existing.** Upstream drops a sandbox's packets in an eBPF program on the tap device (`CubeNet/src`): default deny,
`allow_out`/`deny_out` CIDRs, a TCP reset for a refused connect. It keeps per-sandbox drop *counters* but no per-attempt log;
CubeEgress's audit file covers only HTTP/HTTPS that went through an L7 rule (it was empty in every run). The repo's
`egress_collector.py` assumed a `time/src_ip/host/port/action` JSON line that no component produces.

**What the hardware shows.** A sandbox's tap is named after its address (`192.168.0.2`). `tcpdump -i any` on the guest sees
the VM's first packet of every flow *before* the eBPF policy runs, and sees a forwarded flow again on `eth0` after SNAT. The
guest's own sockets use ports 10000–19999 and cubevs SNATs a sandbox flow from port 30000 up (`cubevs.h MAX_PORT_START`),
so the two cannot be confused. The hypervisor log names the owner: `<sandbox id> … tap: Some("192.168.0.2")`.

**Decision.** `compose/sandbox-host/egress_service.py` (systemd `cubesandbox-egress`) tails both over ssh and serves
`GET /egress/<vm_id>`, the contract `HttpEgressReader` already speaks. Verdicts: `RESET_BY_POLICY` and `NOT_FORWARDED` are BLOCK,
`FORWARDED` is ALLOW, two VMs reaching one destination at once is UNKNOWN (never guessed). It answers 200 only if capture was
continuous from before the VM started; otherwise 409 (partial), 404 (never seen), 503 (down or output not understood).

**Why it fails closed.** The first live run returned an empty 200 for a VM that had made three attempts, because
`tcpdump -Q inout` labels the VM's direction `In` and the parser expected `P`. Two guards now make that class of error loud:
any IPv4 line the parser cannot read turns every answer into 503, and a unit test pins the `In` label. A host canary that
exercises the whole path on a timer is the next step (open, below).

**Alternatives.** (a) CubeEgress L7 rules with `audit`: HTTP(S) only, and every BAM run would need MITM CA trust. Rejected for L3/L4.
(b) eBPF drop counters: per VM but no destination; usable only as a cross-check. (c) A new eBPF probe in the guest: authoritative
but a fork of upstream code. Rejected for the testing server.
**Risks.** Verdict is inferred from forwarding, not from the policy engine; a packet capture loss inside the guest would read
as BLOCK or an empty 200 (mitigated by stream-liveness tracking, not eliminated). DNS goes to a public resolver by default
(`119.29.29.29`); with default deny it is blocked, but any `allow_out` CIDR is open on **all ports**, so never allow a resolver.
**Cost.** One tcpdump on the guest (SYN, UDP and RST only), one python process on the host. **Tier:** T. S: add the canary and
alert on 503. P: replace inference with an in-kernel event (c).

## Decision 2 — Gateway policy hardening

Three gaps found by reading the gateway after the first deployment, each now closed and tested:

1. **`allow_out` was unvalidated for the service role.** With internet enabled at the upstream a sandbox reached the host's tailnet
   address and the gateway itself. The gateway already forced `allow_internet_access=false`, but a service principal could still pass
   any CIDR. Now a non-admin may pass only public IPv4 CIDRs, at most 32; private, loopback, link-local, CGNAT/tailnet, multicast
   ranges and anything overlapping them (`0.0.0.0/0` included) are refused unless the operator lists the exception in
   `CUBE_GW_ALLOWED_PRIVATE` (today only the mock API, `172.20.3.5/32`). L7 `rules`, `maskRequestHost` and `allowPublicTraffic`
   are admin-only. `PUT /sandboxes/{id}/network` gets the same check and can never set `allowInternetAccess`.
2. **Revocation needed a restart.** A revoked token kept working until the gateway restarted. The key file is now re-read when its
   (mtime, inode) changes; an unreadable file keeps the last good set. Live check: a new token works at once, a revoked one is 401 at once.
3. **Developers could starve BAM.** The 9th create was refused `no more resource`, and the cap in the gateway (12) was above the
   real capacity (8). Now `CUBE_GW_MAX_LIVE_TOTAL=8` and `CUBE_GW_MAX_LIVE_SHARED=4`: developers and admins share four slots, BAM
   always has the other four. Measured: with the developer pool saturated, BAM's create-and-exec took 0.37 s.

Also: non-admin paths containing `%`, `;`, `//`, `/.` or `\` are refused (the gateway routes on the raw path). **Tier:** T.

## Decision 3 — Tailnet and the existing WireGuard

**Facts found.** `wg0` (10.88.0.2/24) is a single point-to-point tunnel to one peer, 10.88.0.1, whose endpoint is a public address
on port 51820: the existing ingress hub. No laptop is a peer. Tailscale 1.104.7 was installed on this host on 2026-12-02 09:51 and
the tailnet has two devices (this host and one laptop, both under one account). The install time is all the host records about why;
the owner should confirm it was intended before colleagues are added. Plan constant C-47 recommended Netbird (self-hosted WireGuard mesh) for exactly this need; it is not deployed.

| Option | For colleagues | Cost | Verdict |
|---|---|---|---|
| Existing `wg0` hub | each colleague is a hand-added peer on the hub; traffic hairpins through the hub | key custody and a public hub in the data path | not for developer access |
| Tailscale (present) | invite per person, ACLs, no new server | needs the tailnet owner; the free plan has user limits | **adequate for the testing server** |
| Netbird (plan C-47) | SSO, ACLs, self-hosted | a new service to run | the plan's choice for staging |
| Public HTTPS on the edge | no client software | exposes the control plane; refused by the requirements | rejected |

**Decision.** The gateway is transport-agnostic (it binds listed addresses). Keep `wg0` for ingress and use the tailnet for
developer access *only until* the organisation picks one mesh. Both are justified today because they do different jobs; they
are not both needed for developers. **Open and external:** the host firewall accepts everything arriving on `tailscale0`, so any
future tailnet member could reach every non-loopback listener on this host (22, 80, 18080, 18443, 18091, plus the gateway). A tailnet ACL
allowing only `tcp:23000,23080` to this host fixes that at the source; a host rule would too (`iifname tailscale0 tcp dport {22,23000,23080} accept`) but
changes a shared firewall, so it is proposed, not applied. HTTPS certificates are not enabled on the tailnet (`CertDomains` is empty): gateway traffic is
HTTP inside WireGuard, and the SDK prints a warning for it. **Tier:** T as is; S: one mesh with ACLs; P: TLS end to end.

## Decision 4 — Nested KVM or bare metal

**Upstream's position** is a support policy: the dev-env is not for production, nested virtualization is not supported for compute
nodes, and the one-click bare-metal installer wants an XFS volume at `/data/cubelet`.

**What is actually true here.**
- The host is bare metal with VT-x and `kvm_intel nested=Y`; the guest sees `vmx` and runs the CubeSandbox hypervisor on `/dev/kvm`.
- The XFS requirement is already met *inside the guest*: `/data/cubelet` and `/` are XFS on the guest's own disk image
  (`stat -f`: xfs). The host needs no new partition.
- CPU overhead: 5.1 s in a microVM against 4.8 s in a container for the same 40 M-step loop (about 6 %). A create takes 0.2–0.4 s.
- Memory, process and disk exhaustion inside one VM (a 2 GiB allocation in a 1 GiB VM, a bounded fork bomb, filling `/work`) did not
  affect a neighbour VM or the host, and the host served a new VM afterwards.
- What it costs: capacity is bounded by the guest (4 vCPU, 8 GB, CPU oversubscribed 2x by CubeMaster); the guest is one QEMU
  process, a single point of failure, restored in 37 s.

**Decision.** Stay on the nested guest for testing and do not repartition, add XFS or move to bare metal. If more capacity is
needed, raise the guest (`CUBE_VM_CPUS`, `CUBE_VM_MEMORY_MB`); the host has room (20 threads, 64 GB, a 4 vCPU/8 GB guest).
**Staging:** unchanged unless load tests there disagree. **Production:** bare metal per upstream, because the support position and the
single QEMU process are production risks, not testing blockers. **Not measured:** disk I/O under nesting and behaviour over weeks.

## Decision 5 — Capacity and safe concurrency

CubeMaster admits by `inventory` (CPU 8, memory 8642 MB), i.e. eight 1 vCPU/1 GiB sandboxes, and refuses the ninth. Because the guest
has 4 vCPU, eight CPU-bound sandboxes each take about twice as long (x2.04); six take x1.60; four run at full speed. QEMU's resident
size peaked at 5.3 GB with eight busy VMs. Limits set: total 8, developers/admins sharing 4, per developer 2, BAM 6 within the total, TTL
caps 900 s (developers) and 1800 s (BAM), 1 vCPU/1 GiB for developers. The ramp did not measure the hosted BAM API's own latency; what was
measured is that QEMU peaked at 404 % of the host's 2000 % (four threads of twenty), so the other tenants of this host share the remaining sixteen. **Tier:** T. S/P: re-measure on that hardware.

## Decision 6 — Independent templates for developers

A template alias is `sbam-rt-` + the first 56 hex of the **runtime image digest**, so a developer who changes runtime dependencies
gets a different digest and a different alias. Verified: a derived image (`skill-runtime:devtest`) was built with
`cubesandbox-host.sh template --channel devtest --image skill-runtime:devtest` in 16 s; both templates ran at the same time, each
reporting its own `/etc/sbam-runtime`, the dev one also seeing its marker file and BAM's not; BAM's alias and state were untouched.
Developers cannot register templates (the gateway refuses `/templates` for them), so a template for them is an operator build.

**Limit, not fixed here:** the alias does not contain the template *build hash* (harness and worker code). Two builds from the same runtime
digest but different harness code would fight over one alias, and the shared contract that derives it (`server/contracts`, owned by D3)
is outside this change. Proposed follow-up: an optional alias namespace, e.g. `sbam-rt-<channel>-<hex>`, set by an env var in both the
build script and `template_alias`. Until then, harness changes are tested with a runtime-digest change or on a separate host.

## Decision 7 — Should other dependencies be shared?

Per-stack memory measured now: Keycloak 1.16 GiB, ClamAV 975 MiB, Temporal 483 MiB, Bifrost 277 MiB, Postgres 254 MiB.

| Service | Coupling in code | Verdict |
|---|---|---|
| ClamAV | scan-only over TCP; address is `clamav_host` (`server/api/sbam_api/core/settings.py:100`); signature DB only | **candidate** (975 MiB per developer for no isolation need) |
| Bifrost | stateless router; `bifrost_url` (`settings.py:120`); one place for the real provider key and per-developer budgets | **candidate**, mainly for key custody |
| Keycloak | realm seeded with project clients and redirect URIs | possible later; per-developer redirects make it a project of its own |
| Temporal | workflow code and replay determinism tie it to the worker version; namespaces would be per developer anyway | no |
| Postgres, storage/tusd, promptfoo, toolchain | schema equals code version; `storage`, `promptfoo-jobs` and `toolchain-jobs` are shared *volumes*, i.e. filesystem coupling | no |
| CubeSandbox | needs KVM and a Linux host that laptops lack; isolation is per VM | already shared |

Nothing else was built: there is no measured pain yet, and the first two candidates change deployment for everyone. **Tier:** none needed for T.

## Decision 8 — TLS

Not enabled. Inside the tailnet traffic is WireGuard-encrypted and on the BAM bridge it never leaves the host. The SDK warns when an API
key goes over HTTP to a non-loopback address. Tailnet HTTPS needs the tailnet owner to enable certificates; a private CA would need every
client to trust it. **Tier:** T no; S yes if the gateway is reachable beyond the mesh; P yes.

## Known failures not caused by the infrastructure

`test_e13_6_t02_happy_3_of_3_badge_pass_cubesandbox` and `test_e14_1_t01_full_evidence_certifies_cubesandbox` fail on this host. The three
cases pass inside the VM; the suite's judge then rejects the run (`ASSERTION_FAILED`: `jwt_token` and `state_handoff_id` are null,
and `locked-no-op` has no closing UI message). The generated `action_tool.py` in that fixture literally returns
`"jwt_token": None, "state_handoff_id": None`, so no host can pass it. The test was written on 2026-11-19, before the current judge
assertions; it needs its own issue. It was not weakened.

## Open items

- A canary on a timer that runs one probing sandbox and checks the evidence verdicts end to end.
- Gateway/evidence metrics are exposed (`/metrics` on the gateway, `/healthz` on the evidence service); scraping them needs a job in the shared
  Prometheus under `/srv/apps/monitoring`, which is not this repo's.
- Tailnet ACL, tailnet HTTPS and the choice of one mesh: the tailnet owner.
- The full-host reboot test: see the reboot runbook; it needs a person at the console.
