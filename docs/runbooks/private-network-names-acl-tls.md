# Private network, stable service names, ACLs, TLS and monitoring (shared testing server)

Status 2026-12-04. Everything here was read from the host (`tailscale status --json`, `getent`, nft, the monitoring stack) before anything was proposed. Nothing in the tailnet admin console was changed: that is owner-side.

## What already exists (reuse before adding)

| Capability | Evidence | Use |
|---|---|---|
| Tailscale with **MagicDNS on**, suffix `tail5c092b.ts.net`; this node resolves as `digibullserver1.tail5c092b.ts.net` → its tailnet address | `getent hosts digibullserver1.tail5c092b.ts.net`; `MagicDNSEnabled: true` | zero-infrastructure private names for every tailnet member (two devices today) |
| This node's login is the tailnet **owner/admin** (`cap/is-owner`, `cap/is-admin`) | `tailscale status --json` CapMap | ACLs, HTTPS certificates and invitations are done by the account owner in the admin console, not by this host |
| WireGuard `wg0` (10.88.0.2 ↔ the OCI ingress VM `bam-edge`) | `wg show` | public ingress path only; not for developer access (one peer, hub-and-spoke, key custody per peer) |
| Netbird | plan constant C-47, `compose/netbird/policies.json` | the plan's mesh for deployed VMs; not deployed here. Do not run it **and** Tailscale for the same job: pick one (decision below) |
| node_exporter **textfile collector** wired into the shared Prometheus | `monitoring/compose.yaml` (`--collector.textfile.directory=/textfile`), `/srv/data/monitoring/textfile` (already used by `oci.prom`) | monitoring without a new scrape job, token or network path |

## Stable service names

The requirement: a developer's configuration must not change when a service moves. Three names, one per service, never a host name or an address:

| Service | Name (suggested) | Reached by | Today resolves to |
|---|---|---|---|
| Sandbox gateway (API + data plane) | `cubesandbox.<zone>` | developers, hosted workers | this host |
| Egress evidence service | `evidence.<zone>` | hosted workers only (private bridge) | this host's bridge address |
| Vault (OpenBao) | `vault.<zone>` | hosted workers only; **never developers** | this host, loopback/bridge only |

How to get `<zone>` without new infrastructure, in order of effort:

1. **Now, no change:** use the MagicDNS name of the node that runs the service (`digibullserver1.tail5c092b.ts.net`). It is stable until the service moves to another node, and moving means renaming nodes. Fine for a two-device tailnet.
2. **When the first service moves:** give the tailnet a private zone with **split DNS** (admin console → DNS → Nameservers → custom nameserver for `sbam.internal` pointing at the tailnet address of a tiny resolver; a dnsmasq/CoreDNS with a three-line zone file on any always-on node). A move is then one record. This adds one small service; only worth it at that point.
3. Hosted containers use Docker's `extra_hosts` (or a network alias) for the same names, so the `.env` of the BAM stack carries names too.

The SDK accepts host names for the API and the data plane (rehearsal: a second gateway at a name, `RESULT: OK`), so nothing in the clients needs to change.

## Access control (tailnet ACL: owner action)

Today the host firewall accepts everything arriving on `tailscale0` (`/etc/nftables.conf`: `iifname "tailscale0" accept`), so any tailnet member reaches every non-loopback listener of this host (22, 80, 18080/18443, 18091 imbo, 23000/23080 gateway). With two devices that is acceptable; before colleagues join it is not. The restriction belongs at the source, in the tailnet policy (HuJSON):

```jsonc
{
  "groups": { "group:sbam-devs": ["alice@digibull.ai", "bob@digibull.ai"] },   // the colleagues' tailnet logins
  "acls": [
    // developers reach only the sandbox gateway (API and data plane) on this host
    { "action": "accept", "src": ["group:sbam-devs"], "dst": ["digibullserver1:23000,23080"] },
    // the owner keeps full access
    { "action": "accept", "src": ["autogroup:admin"], "dst": ["*:*"] }
  ]
}
```

Notes: the evidence service (`23090`) and OpenBao (`8200`) are **not** on the tailnet at all (bridge/loopback only) and stay that way: developers get no vault or evidence access. A host-side belt-and-braces rule
(`iifname "tailscale0" tcp dport {22,23000,23080} accept`, everything else dropped) changes the shared firewall file owned by the infra repo; it is proposed, not applied, and `nft -c -f` should check it first.

## TLS

- Between a developer and the gateway the traffic is WireGuard-encrypted inside the tailnet; the SDK still prints a warning for `http://`. Inside the BAM host (worker → gateway over the bridge) it never leaves the machine.
- Tailnet HTTPS certificates are **not enabled** (`CertDomains` empty). Enabling them is an admin-console switch (DNS → HTTPS Certificates). Then `tailscale serve --https=23443 http://127.0.0.1:23000`-style fronting (or the gateway reading a cert from `tailscale cert`) gives `https://digibullserver1.tail5c092b.ts.net`.
- Not needed until the gateway is reachable outside the mesh, or the service moves to a cloud network that is not WireGuard-encrypted. **Owner action:** enable HTTPS certificates when wanted.

## Monitoring

Integrated without touching the shared Prometheus configuration: `ops/cubesandbox/metrics_textfile.py` (timer `cubesandbox-metrics`, every minute) writes `/srv/data/monitoring/textfile/cubesandbox.prom`, which the existing node-exporter already serves:

`cubesandbox_gateway_up`, `cubesandbox_evidence_up`, `cubesandbox_unit_active{unit}`, `cubesandbox_canary_success`, `cubesandbox_canary_last_run_timestamp_seconds`, `cube_gateway_sandboxes_live`, `cube_gateway_capacity_total`, `cube_gateway_requests_total{plane,status}`,
`sbam_backup_last_ok`, `sbam_backup_last_finished_timestamp_seconds`, `sbam_vault_unsealed`.

Suggested alerts (put them with the other rules in the monitoring stack when you add alerting; there are none today): `cubesandbox_canary_success == 0` for 15 m, `time() - sbam_backup_last_finished_timestamp_seconds > 93600`, `sbam_vault_unsealed == 0` for 10 m after a reboot, `cubesandbox_evidence_up == 0` for 5 m.
Owner-side: Grafana panels and alert routing (the monitoring stack lives under `/srv/apps/monitoring`, deployed from the infra repo).
