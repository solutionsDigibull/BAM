# Relocating the shared infrastructure (restructuring, dedicated hardware, cloud)

Status 2026-12-04: **inventory, procedures and rehearsals done; no live migration performed.** Decisions and evidence: [ADR 0057](../adr/0057-portability-and-relocation.md).
The plan is deliberately boring: move one component at a time, behind a name, with the old one kept running until the new one passes the acceptance suite.
No Kubernetes, no distributed storage, no new orchestrator: BAM's own `scripts/deploy.sh` / `backup.sh` / `restore-drill.sh` and the
CubeSandbox installer are the tools.

## 1. Migration inventory

State = what must be copied or restored. Coupling = what names this server and has to be reconfigured. "Where" is the evidence.

### CubeSandbox host (this change)

| Item | State / coupling | Where | On relocation |
|---|---|---|---|
| Guest disk image (13 GB qcow2: CubeSandbox, **registered templates**, the guest's registry) | state | `$CUBE_HOST_ROOT/.workdir` (`scripts/cubesandbox-host.sh` `WORK`) | copy the image **with the guest stopped**, or rebuild: templates are reproducible (`template`, ~16 s each) |
| Principals (hashed tokens) | state, secret | `$CUBE_HOST_ROOT/secrets/keys.json` (0600) | copy; tokens are hashes, clients keep theirs |
| Sandbox ledger (owner, quota) | state | `$CUBE_HOST_ROOT/state/gateway.db` | copy, or start empty: the reconcile timer re-learns nothing it needs |
| Template state / pins / channels | state | `$CUBE_HOST_ROOT/state/template*.env`, `*.pin` | copy |
| Egress/evidence token, canary token, guest ssh key | secret | `$CUBE_HOST_ROOT/secrets/*.token`, `~/.ssh/cubesandbox_guest_ed25519` | copy; rotate if the old host is untrusted |
| Gateway/evidence/canary programs, units | code | `/opt/digibull/cubesandbox/releases/<commit>/` | `install.sh` from the same commit; units are **rendered** (`@SERVICE_USER@ @HOST_ROOT@ @INSTALL_ROOT@`) |
| Listen addresses, client-facing URLs | coupling | `/etc/digibull/cubesandbox.env` (`CUBE_GW_*_LISTEN`, `CUBE_GW`, `CUBE_HOST_IP`, `EGRESS_URL`) | edit this one file |
| Upstream CubeSandbox checkout | dependency | `CUBE_DEVENV_DIR`, pinned `fea5e749` | clone at that commit; `preflight` prints it |
| Hardware | coupling | `/dev/kvm`, nested KVM, 4 vCPU/8 GB, 60 GiB disk | `cubesandbox-host.sh preflight` (FAIL/WARN per item) |
| Developer configuration | coupling | `CUBE_API_URL`, `CUBE_PROXY_NODE_IP` | use a **name**: the SDK accepts a host name for both (rehearsed) |

### Hosted BAM stack (as found; not changed)

| Item | State / coupling | Evidence | Verdict |
|---|---|---|---|
| Compose files, bind-mounted config, **application source** | coupling | `bam-stack.service` runs `docker compose … -f compose/compose.yaml -f compose/compose.override.yaml` with `WorkingDirectory=/home/admin/BAM`; `compose.override.yaml` bind-mounts `../server` and `../client` and runs `watchfiles` (workers) and `uvicorn --reload` (api) | **a development layout on a shared server**: any edit or branch switch restarts workers (seen: `KeyboardInterrupt` in `worker-llm/build/test/certify` logs during this work) |
| Public edge | coupling | `/home/admin/bam-edge/compose.public.yaml`, `Caddyfile`: `*.137.23.52.171.sslip.io`, `KC_HOSTNAME`, `KEYCLOAK_ISSUER`, `AUTH_URL` | hostnames are an IP-derived name: moving the edge IP changes the Keycloak issuer and every login |
| PostgreSQL (5 DBs), `sbam_storage`, `sbam_cognee_data`, other volumes | state | `scripts/backup.sh` `DATABASES=(sbam temporal temporal_visibility keycloak langfuse)`, `VOLUMES=(storage cognee_data)`; live: 482 MB of databases | **not backed up on this server**, see §6 |
| Docker data root | coupling | `/srv/docker` (`/home/srv/docker`, excluded from the restic job) | named volumes live there |
| Secrets | state | `compose/.env` (untracked, mode 0600) in the checkout; deployed environments use Docker secrets (`compose.deploy.yaml`, `/etc/sbam/secrets`) | move to the deploy layout (§5) |
| Vault | state, secret, coupling | `bam-vault.service` → `docker compose -f /srv/sbam-secure/openbao/compose.yaml`; LUKS2 volume `sbam_secure`, one passphrase keyslot, not opened at boot | **the one stateful service that must stay manual**; can move to its own node (§4) |
| Worker → sandbox | coupling | `CUBE_API_URL`, `CUBE_PROXY_NODE_IP`, `SANDBOX_EGRESS_URL` in `compose/.env` (`172.20.3.1`, the Docker bridge address) | change to a name |
| Mock API reachable from VMs | coupling | `MOCK_API_IP=172.20.3.5` and `CUBE_GW_ALLOWED_PRIVATE=172.20.3.5/32` | a Docker-assigned address: pin it or allow-list its subnet by name |
| Tailnet / WireGuard | coupling | `imbo.service` publishes on `100.114.192.63:18091`; gateway listens on the tailnet and bridge addresses; `wg0` 10.88.0.2 ↔ the ingress hub | addresses are env settings, not code |
| Registry | state | `registry:2` container (local images, template build registry is the **guest's** own) | rebuildable |
| Other VMs | workload | three DigiShell guests, `/etc/digibull/vms.d/*.conf` | managed by `digibull-vmctl`; moved by copying their disks with the guest off |

## 2. Dependency graph

```
developer laptops ─(tailnet/Netbird, by NAME)─▶ cube gateway ─▶ [loopback] CubeAPI/CubeProxy ─▶ QEMU guest ─▶ microVMs
hosted BAM workers ─(bridge/network, by NAME)─▶ cube gateway           ▲                          │ taps
hosted worker-test ─▶ egress evidence service ────────ssh/tcpdump──────┴──────────────────────────┘
                              │
BAM stack: web ─▶ api ─▶ postgres(5 DBs) · temporal · keycloak · tusd/storage · bifrost · clamav · cognee
           workers ─▶ temporal · postgres · storage volume · bifrost · cube gateway · mock-api
vault (OpenBao on LUKS) ◀── BAM secret delivery (ADR 0051)        edge Caddy ─▶ web, keycloak (public names)
Start order: LUKS unlock (manual) → bam-vault → docker/bam-stack · cubesandbox-guest → gateway/evidence/timers · digibull-vms
```

Edges that cross hosts after a split, and what carries them: gateway ⇄ guest is loopback today (upstream binds loopback; keep the gateway on the same node as
the guest); workers → gateway and → evidence are authenticated HTTP (bearer tokens) over a private network; workers → vault is HTTPS to a name.

## 3. Configuration requirements for a relocation

1. A private DNS zone (or tailnet names) with **three stable names**: the sandbox gateway (`CUBE_GW`, `CUBE_HOST_IP`), the evidence service (`EGRESS_URL`), the vault. Clients, workers and developers use only those.
2. On the new host: KVM (`preflight`), the upstream checkout at the pinned commit, `INSTALL_ROOT`, `CUBE_HOST_ROOT` and `SERVICE_USER` chosen; everything else is in `cubesandbox.env`.
3. The BAM side: `SANDBOX_TEMPLATE_CHANNEL` empty (default alias) or a release channel; `CUBE_GW_ALLOWED_PRIVATE` for any private target a service principal may allow-list (the mock API).
4. TLS when the gateway leaves a private WireGuard mesh (not needed inside one): terminate at a proxy in front of the gateway; clients change `http://` to `https://` only.

## 4. Relocation procedures

All use **new-beside-old**: bring the target up, prove it, switch the name, keep the source for the rollback window.

### A. CubeSandbox to dedicated hardware or a cloud VM (nested/bare-metal capable)

1. `scripts/cubesandbox-host.sh preflight` on the target. Fix every FAIL.
2. `sudo ops/cubesandbox/install.sh` from the deployed commit (creates the venv, renders units, writes `release.json`); edit `/etc/digibull/cubesandbox.env` (listen addresses, URLs).
3. Copy secrets and state: `secrets/` and `state/gateway.db`, `state/template*.env` (keep 0600/0700).
4. Guest: **either** copy the image (stop the old guest first: `systemctl stop cubesandbox-guest`, ~30 s; copy 13 GB; start on the target) **or** `cubesandbox-host.sh bootstrap && install && template` on the target (new guest, templates rebuilt in ~1 min each). The second needs no downtime on the source and is the default.
5. `ops/cubesandbox/acceptance.sh --e13-1` on the target (it reads the target's own env). Then move the DNS name. Developers and workers change nothing.
6. Rollback: point the name back; the source host was never stopped (path 4, rebuild).

Downtime: none for sandbox users (rebuild path); ≈ stop + 13 GB copy + 40 s start for the copy path (the copy dominates).

### B. Hosted BAM to another node or cloud (single-host → multi-host)

BAM already ships the multi-host design: `compose.yaml` + `compose.deploy.yaml` + `compose.<env>.yaml`, images by digest (`release.env`), secrets as Docker secrets, `scripts/deploy.sh` with automatic rollback, `scripts/backup.sh`, `scripts/restore-drill.sh`, and Netbird between VMs (TD §20). Moving the hosted stack means **adopting that layout** (§5), not inventing one.

1. Build the release images from a commit; record digests in a `release.env`.
2. On the target: `/etc/sbam/<env>.env`, `/etc/sbam/secrets/`, then `restore-drill.sh`-style restore of the latest backup set (§6) into fresh volumes.
3. `scripts/deploy.sh --env <env> --id <commit> --release release.env --bundle <checkout>`; smoke; switch the public name.
4. Rollback: switch the name back; or `deploy.sh` redeploys the previous release on the same host.

### C. Vault (OpenBao + LUKS) to its own node

1. New node: LUKS container created there (new passphrase, separate authorization), OpenBao installed from the same image digest.
2. Raft/file backend data copied while OpenBao is sealed and stopped on the source (a snapshot is a file copy of a quiescent store); unseal on the target. **Downtime = the copy + unseal**, minutes; secrets are served from the old node until the cut.
3. Workers switch to the new vault name. Never copy `unseal/` or `init-output.txt` over an untrusted link; this needs the passphrase holder and separate authorization. Nothing in this repo changes key slots or enrols a TPM.

## 5. Making the hosted stack relocatable (plan; needs approval, not done)

Current state is the dev layout (bind-mounted source, hot reload, `compose/.env` in the checkout). The existing production-grade mechanism is the **deploy layout**: this
server then becomes the `dev` environment VM of TD §20.1. Steps, each reversible, none touching data volumes (`deploy.sh` never runs `down`/`-v`):

1. Build `sbam-api`, `sbam-worker`, `sbam-web` `prod` images from a commit, push to the local `registry`, write `release.env` with their digests.
2. Create `/etc/sbam/dev.env` and `/etc/sbam/secrets/` from `compose/.env` (moves secrets out of the checkout).
3. Isolated rehearsal on the same host under another project name and ports (or on a second machine): restore a backup set, deploy with `deploy.sh`, run the smoke set. The BAM drill refuses to run next to live SBAM volumes, so on a shared host this is a manual rehearsal.
4. Cut over in a window: `bam-stack.service` points at the release dir; rollback = previous release (`deploy.sh` keeps it).

Hot reload stays where it belongs, in developers' own `make up` environments.

## 6. Backups and restoration

| Data | Today on this server | Needed |
|---|---|---|
| 5 PostgreSQL DBs (sbam, temporal, temporal_visibility, keycloak, langfuse) | **not dumped**: the nightly `digibull-backup` dumps only containers labelled `digibull.backup=postgres`, and `sbam-postgres-1` has no such label; `/home/srv/docker` is excluded | install BAM's `scripts/backup.sh` (pg_dump -Fc per DB + volume tars + manifest) or add the label (recreates postgres: a window) |
| `sbam_storage`, `sbam_cognee_data` volumes | not backed up (inside the excluded docker root) | same `backup.sh` |
| Vault data (`/srv/sbam-secure`) | included in restic **as plaintext paths** (the mounted LUKS content under `/home`) when mounted; restic encrypts the repository | decide whether that is wanted; if not, exclude and back up the OpenBao snapshot separately |
| CubeSandbox secrets, state, env file | in `/home` → restic (nightly) | fine; add `/etc/digibull` (already `/etc`) |
| CubeSandbox guest image | in `/home` → restic **while the guest runs: not crash-safe** | exclude the qcow2; templates are reproducible, keep `template*.env` and the upstream commit |
| Off-site copy | `OFFSITE_REPOSITORY` unset | set it (owner) |

Restoration is rehearsed (§7). RPO today for BAM data on this server is "whenever someone dumps by hand": the single most important gap found.

## 7. Rehearsals performed (isolated, no interruption)

| Rehearsal | Result |
|---|---|
| Backup set of the live stack (5 × `pg_dump -Fc`, 2 volume tars, `SHA256SUMS`), restored into a throwaway PostgreSQL on a network-less container | 482 MB of databases restored in **8 s**; table counts equal live (sbam 58, keycloak 101, temporal 40); `sbam.users` 6 = 6; alembic head `0078_tenant_licenses`; checksums verified |
| Gateway relocation: copied `keys.json`, `gateway.db`, `template.env` to a new root; second gateway on other ports, env-only configuration; a developer smoke test addressed **by host name** for both API and data plane | `RESULT: OK` (uid 10001, internet blocked, sandbox destroyed) |
| `preflight` and `acceptance.sh --quick` on this host | preflight PASS; acceptance 10/10 |
| Not rehearsed | live guest image copy (needs the guest stopped), a second machine, cloud, vault move |

A mistake during the rehearsal is worth recording: a broad `pkill -f` stopped the live gateway for about five seconds before systemd restarted it (ledger intact, no sandbox affected). Use the unit, never a pattern.

## 8. Downtime estimates and data consistency

| Operation | Estimate | Basis |
|---|---|---|
| Gateway/evidence restart or move | seconds | `Restart=always`, measured |
| Guest restart | 37 s to healthy | measured |
| New template on a new guest | 16 s per template, plus ~5 min for a fresh guest + CubeSandbox install | measured / install log |
| Database restore (this size) | 8 s | measured; scales with data |
| BAM stack cut-over | `up -d --wait` ≈ 2–5 min; workers drain up to 150 s (`stop_grace_period`) | `compose.deploy.yaml` |
| Vault move | minutes, manual | quiescent copy + unseal |

Consistency: `pg_dump -Fc` is a consistent snapshot per database; the five are dumped one after another, so a restore point is per-database. Temporal and SBAM reference each other
only by IDs, and `restore-drill.sh` replays what was in flight (Temporal resumes workflows). For a **planned** move, quiesce first: stop new work (drain workers), dump, restore, switch. Sandboxes hold no durable state.

## 9. Rollback

Every step above keeps the source intact until the target passes acceptance: DNS name back, previous release (`install.sh --rollback`, `deploy.sh` automatic rollback), or the old guest.
Template rollback: `cubesandbox-host.sh rollback`. Template promotion without a hash window: build under a channel, verify, then switch the workers' `SANDBOX_TEMPLATE_CHANNEL` (ADR 0056 decision 6).

## 10. Post-migration acceptance suite

1. `scripts/cubesandbox-host.sh preflight` (hardware) · 2. `ops/cubesandbox/acceptance.sh` (units, manifest, gateway 401, evidence, canary, developer smoke, security suite; `--e13-1` adds the host acceptance) ·
3. a developer laptop runs `dev_smoke.py` against the **name** · 4. hosted: `scripts/staging-proof.sh` / the E15 stack specs against the target (`stack`, `stack-build` projects) ·
5. restore proof: row counts and frozen-artifact hashes (`python -m sbam_api.artifacts.verify --all`, part of `restore-drill.sh`) · 6. rollback proof: switch the name back and re-run 2.
