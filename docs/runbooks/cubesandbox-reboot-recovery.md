# Full host reboot: plan, readiness and recovery (shared CubeSandbox host)

Status: **prepared, not yet executed.** A reboot of this server restarts every service on it, including things this change does not
own, so it needs a person's go-ahead. Everything below was read from the host on 2026-12-04; re-check the "before" list on the day.

## What is already proven without rebooting

- `systemctl restart cubesandbox-guest` (clean poweroff, boot, CubeSandbox start) is healthy again in **37 s**, including the egress
  evidence service reconnecting and a developer smoke test passing afterwards.
- Gateway restart: running sandboxes keep their owner (ledger in sqlite), other developers still get 404, quota is still counted.
- Capture stream killed: evidence goes 503, recovers in ~1.5 s, a VM that lived through the gap is answered 409, never a false "clean".
- Release upgrade and rollback of the service programs (`ops/cubesandbox/install.sh`, `--rollback`) with the services healthy after each.

## Boot order after a reboot

1. LVM volumes mount (`/home`, `/srv` is a bind of `/home/srv`). The CubeSandbox disk image (13 GB), tokens and ledger live under
   `/srv/data/cubesandbox` — persistent.
2. `docker`, `tailscaled`, `wg-quick@wg0`, `nftables`, `NetworkManager`/`wpa_supplicant` (enabled).
3. `cubesandbox-guest` boots the guest (`Before=cubesandbox-host`), ~35 s to a healthy CubeAPI.
4. `cubesandbox-gateway` and `cubesandbox-egress` start (they bind the tailnet and the BAM bridge address with `IP_FREEBIND`, so order
   against Tailscale/Docker does not matter), `cubesandbox-host.timer` heals anything missing within 15 minutes, the reconcile timer runs every minute.
5. BAM's compose stack: 27 containers are `unless-stopped` and return on their own; the one-shot init jobs are `no` by design.

## Blockers found — resolve or accept before rebooting

| # | Finding | Why it matters | Needed |
|---|---|---|---|
| 1 | `/srv/sbam-secure` is a **LUKS volume with no key file** (`/etc/crypttab`: `luks,nofail`). It holds `bam-openbao` (config, data, unseal). | After a reboot the volume stays locked until someone enters the passphrase; OpenBao cannot start, and a container that bind-mounts a missing directory may create an empty one on the root filesystem. BAM's Vault-backed features are down until it is unlocked and OpenBao restarted. | the person holding the passphrase, at the console or over ssh (`cryptsetup open` then `mount`, then `docker restart bam-openbao`) |
| 2 | Three QEMU VMs (`digishell-vm-kde`, `-kde-clone`, `digishell-vm`) are running under `admin`, started by hand, not by systemd. | A reboot kills them without a clean guest shutdown and nothing restarts them. | their owners shut them down first, or accept the loss |
| 3 | A graphical session is open on `seat0` and one ssh session (from the tailnet laptop). | The reboot ends both. | whoever is using them |
| 4 | The `imbo` container has restart policy `no`. | It will not come back. | restart it by hand, or leave it |
| 5 | The host is on Wi-Fi (`wlx2887bac7ea71`, the wired port is down); remote access after boot is over Tailscale. | If Wi-Fi does not join, the host is unreachable until someone is at it. | someone able to reach the console for the first 10 minutes |

## Before (on the day)

1. `scripts/cubesandbox-host.sh status` healthy; `cubesandbox-gateway`, `-egress`, both timers active; template `READY`.
2. No live sandboxes: `curl -H "Authorization: Bearer $(cat $CUBE_HOST_ROOT/secrets/ops-admin.token)" http://100.114.192.63:23000/metrics | grep sandboxes_live` is 0; no Temporal workflow mid-test.
3. Back up what cannot be regenerated: `/srv/data/cubesandbox/secrets` (tokens: reissue is possible but every client breaks), `/srv/data/cubesandbox/state/gateway.db`,
   `/etc/digibull/cubesandbox.env`, and BAM's own backup (`compose/backup`, `sbam-backup.timer`: confirm the last run). Copy to somewhere that is not `/srv`.
4. Stop the guest cleanly yourself so the shutdown is not racing the reboot: `sudo systemctl stop cubesandbox-guest` (waits up to 300 s).
5. Tell the other users of this host (blockers 2 and 3).

## Expected downtime

| What | Expected |
|---|---|
| Host reboot to ssh | 2–4 min (not measured: this has not been rebooted) |
| LUKS unlock and OpenBao restart | as long as it takes to reach the passphrase holder |
| BAM stack back | 2–5 min after docker starts (not measured) |
| CubeSandbox usable | host up + ~40 s (the guest restart above, measured) |

Hosted BAM's non-sandbox features are up before CubeSandbox; testing runs fail with `TESTING_BLOCKED`-class errors until the sandbox is back, never as passes.

## After

1. `scripts/cubesandbox-host.sh status`; `systemctl is-active cubesandbox-guest cubesandbox-gateway cubesandbox-egress`.
2. Evidence service up: `curl -H "Authorization: Bearer $(cat $CUBE_HOST_ROOT/secrets/egress-reader.token)" http://172.20.3.1:23090/healthz` → `up`.
3. `compose/sandbox-host/dev_smoke.py` from a laptop, then `compose/sandbox-host/security_check.py` on the host (36 checks), then the E13.1 suite
   (command in the local-host runbook).
4. A VM started before the evidence service was up gets a 409 evidence answer; that is correct, start a new one.
5. If anything is wrong: `ops/cubesandbox/install.sh --rollback` for the programs, `scripts/cubesandbox-host.sh rollback` for the template.

## Fallback access

Tailscale (`ssh admin@100.114.192.63`), then the LAN address of the Wi-Fi interface, then the console. The ssh keys and Tailscale node key are on `/`, `/var` and
`/home`, all of which persist.
