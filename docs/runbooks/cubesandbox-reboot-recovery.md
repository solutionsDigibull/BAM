# Full host reboot: plan, checklist, recovery (shared testing server)

Status 2026-12-04: **prepared, not executed.** Nothing here reboots the machine. It supersedes the first version of this page, which was wrong on two points (imbo is systemd-managed and does return; `bam-stack.service` was assumed running but is not, see "Known state").

## Inventory: what runs, and how it comes back

| Component | Managed by | Comes back on its own? | Notes |
|---|---|---|---|
| ssh, Tailscale (`tailscaled`), WireGuard `wg-quick@wg0`, nftables, NetworkManager (Wi-Fi first, wired failover), fail2ban, Docker | systemd, enabled | yes | remote access path is Tailscale then LAN; the host is on Wi-Fi |
| LUKS volume `sbam_secure` | **nothing** (crypttab is not processed: `cryptdisks*` masked, no `systemd-cryptsetup`) | **no, by design: a person unlocks it** | `sudo digibull-unlock-secure` |
| OpenBao (`bam-openbao`) | `bam-vault.service` (`RequiresMountsFor=/srv/sbam-secure`); container restart policy `no` | after the unlock | cannot start against an empty directory |
| BAM stack (30 containers) | **`bam-stack.service` is enabled but currently inactive: the containers were started by hand** | containers have `restart: unless-stopped`, so Docker brings them back; the unit then reconciles | one authoritative manager = `bam-stack.service`; reconcile once with `systemctl start bam-stack` (idempotent `up -d --wait`) in a quiet window |
| edge Caddy `bam-edge-proxy`, monitoring stack, `registry` | Docker restart policy | yes | public TLS state is in `/home/admin/bam-edge/caddy-data` |
| imbo | `imbo.service` (Restart=always) | yes | |
| CubeSandbox: guest, gateway, evidence, canary, metrics, reconcile, ensure | systemd units/timers (`ops/cubesandbox`) | yes, in that order | guest ≈ 37 s to healthy |
| BAM backups | `sbam-backup.timer` (nightly), `sbam-backup-prune.timer`, `sbam-vault-backup.timer` (weekly), rest-server container | yes | the repository server must be up before the first run |
| DigiShell VMs (`digishell-vm`, `-kde`, `-kde-clone`) | `digibull-vms.service` (stops them gracefully via ACPI; **autostart off**) | **no** (on demand) | start with `digibull-vmctl start <name>`; set `AUTOSTART=yes` only with their owners' agreement |
| Desktop session on seat0, ssh sessions | login | no | a reboot ends them |

Classification: **automatic** = everything above marked yes. **On demand** = the three VMs. **Manual authorization** = the LUKS unlock and, after it, nothing else.

## Startup dependency graph

```
firmware → Wi-Fi/NetworkManager → tailscaled · wg0 · nftables · ssh ───────────────► remote admin is back (first)
        → docker ─┬─► monitoring · registry · edge proxy · backup rest-server
                  ├─► imbo
                  └─► [LUKS unlock by a person] → bam-vault → bam-stack (30 containers; workers drain/ready) ─► public portal
        → cubesandbox-guest (≈37 s) → gateway · evidence · reconcile · canary · metrics timers
        → digibull-vms (adopts nothing; starts only AUTOSTART=yes VMs)
```

## Known state (read from the host, 2026-12-04)

- `/etc/crypttab`: `sbam_secure … none luks,nofail`; fstab entry `nofail`; a missing volume does not stop the boot.
- Fail-closed when locked: `bam-vault` fails (`RequiresMountsFor`), `bam-stack` requires it and does not start, OpenBao is not started by Docker (restart policy `no`). Untested at boot; it is a design conclusion from the unit files plus Docker's bind-mount behaviour.
- Backups before the reboot: BAM databases and volumes (nightly), encrypted vault image (weekly + on demand `sudo /opt/sbam/bin/vault-backup.sh`), host files. **All local**: they do not survive loss of this machine (see `backup-this-server.md`).

## Pre-reboot checklist

1. Tell the people using this host: the desktop session, the ssh session(s), the DigiShell owners (their VMs are powered off gracefully by `digibull-vms` at shutdown and **stay off** afterwards).
2. `ops/hosted/post-reboot-acceptance.sh --after-unlock` is green now (the baseline; it is read-only).
3. Quiet system: no live sandboxes (`curl -H "Authorization: Bearer …" <gateway>/metrics | grep sandboxes_live` is 0), no Temporal workflow mid-test, no e2e run, no backup running (`systemctl is-active sbam-backup` inactive).
4. Fresh backups: `sudo systemctl start sbam-backup` (check `log.jsonl` says OK), `sudo /opt/sbam/bin/vault-backup.sh`, `sudo ops/backup/verify-restore.sh`.
5. The restic repository key and the LUKS passphrase are available **to a person**, off this host (password manager). Without the passphrase the vault stays locked; without the key the backups are unreadable.
6. Console or a second path to the machine for the first minutes (Wi-Fi may not rejoin): someone able to reach the keyboard, or the router/LAN address known. Fallback order: `ssh admin@digibullserver1.tail5c092b.ts.net` → LAN address of the Wi-Fi interface → console.
7. Rollback arrangements: previous CubeSandbox release (`install.sh --rollback`), template rollback (`cubesandbox-host.sh rollback`), the BAM release (`deploy.sh` previous release once adopted; until then the working tree at the committed revision).

## Graceful shutdown sequence (what `systemctl reboot` does, in order)

1. `digibull-vms` stop → `digibull-vmctl stop-all`: ACPI power-off of each VM in parallel (measured 2 s for a test guest; guests that ignore it get a loud `quit` after 120 s).
2. `cubesandbox-guest` stop → `cubesandbox-host.sh stop` (clean guest poweroff, up to 300 s); gateway/evidence stop (Restart=always is overridden by the stop).
3. `bam-stack` is inactive today, so Docker stops containers at its own shutdown (`stop_grace_period`; workers drain on SIGTERM up to 120 s). After reconciliation `bam-stack` stops them in order first.
4. `bam-vault` stop (`docker compose stop`), then the filesystems unmount; the LUKS mapping closes with them.

Expected shutdown time: 2–5 minutes, dominated by the worker drain and the guest poweroff.

## After the reboot

1. Reach the host (Tailscale). Boot to ssh: expected 2–4 minutes (not measured; the last reboot on 2026-12-02 passed `post-reboot-check.sh`).
2. `ops/hosted/post-reboot-acceptance.sh` (before the unlock): the locked state must fail closed (OpenBao not running, volume unmounted).
3. The passphrase holder runs `sudo digibull-unlock-secure` (prompts; opens, mounts, restarts the vault, waits for OpenBao health 200, starts `bam-stack`).
4. `ops/hosted/post-reboot-acceptance.sh --after-unlock`: network, vault, stack health, portal through the public edge, CubeSandbox acceptance, backups armed and current, VM manager, no failed units.
5. Start the DigiShell VMs that are wanted: `digibull-vmctl start <name>`.
6. Verify the first scheduled backup and canary ran (`log.jsonl`, `systemctl status cubesandbox-canary`).

Expected downtime: remote access ≈ 3 min; CubeSandbox ≈ host-up + 40 s; **BAM as a whole = host-up + the time to reach the passphrase holder + 2–5 min** for the stack; public portal returns with it.

## Recovery

| Symptom | Action |
|---|---|
| no network after boot | console; `nmcli`; check the Wi-Fi profile priority (`50-digibull-wifi-first`); wired port is down by design |
| volume locked, stack down | `sudo digibull-unlock-secure` |
| OpenBao sealed after unlock | `docker logs bam-openbao`; the unseal material is in the encrypted volume; do not paste it anywhere |
| BAM containers unhealthy | `docker compose … ps`; `bam-stack` logs; workers need Temporal and Postgres first |
| CubeSandbox down | `cubesandbox-host.sh status`; `systemctl restart cubesandbox-guest`; template `READY`? else `cubesandbox-host.sh template` |
| evidence 409 right after boot | expected for sandboxes created before the service was up; start a new one |
| a VM did not return | `digibull-vmctl start <name>` (refuses if its disk is already open) |
| data loss | `backup-this-server.md` restoration table |

## Interrupted workloads and approvals

| Workload | Interrupted by a reboot? | Needs approval from |
|---|---|---|
| Hosted BAM, public portal, Temporal workflows | yes, minutes (workflows resume) | the platform owner |
| CubeSandbox runs in flight | yes (sandboxes are ephemeral) | owner; schedule outside test runs |
| DigiShell VMs | powered off gracefully, stay off | their owners (Codex/other agents and users) |
| Desktop and ssh sessions | yes | whoever is logged in |
| Vault | unavailable until unlocked | the passphrase holder |

## Remaining risks

Boot-time behaviour of the fail-closed vault path is reasoned, not observed. Wi-Fi-only connectivity. All backups are local until an offsite destination is approved. `bam-stack.service` has never started this stack: its first real run will be at (or before) the reboot, so reconcile it beforehand.
