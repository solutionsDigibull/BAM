# Backups on the shared testing server (interim local repository, restoration, offsite options)

Status 2026-12-04. Implements BAM's existing backup automation (E16.5: `scripts/backup.sh`, `backup-prune.sh`, `restore-drill.sh`, [backup-restore.md](backup-restore.md)) on this server. Nothing new was invented
for the databases and volumes; two small scripts were added for what the E16 tooling does not cover (the encrypted vault volume and a restore check against the real repository).

## Local backups are not disaster recovery

The repository is a restic rest-server (append-only, TLS, per-environment login) on **this same server and the same NVMe**. It protects against mistakes, a bad deploy, corruption and a compromised application account
(append-only: the VM's login cannot delete). It does **not** survive loss of the machine, the disk, the site or a root compromise of this host. The independent copy is a separate decision (below) and is **not done**.

## What is backed up, by what, how often

| Data | Mechanism | Schedule | Verified |
|---|---|---|---|
| PostgreSQL: `sbam`, `temporal`, `temporal_visibility`, `keycloak`, `langfuse` | `backup.sh` → `pg_dump -Fc` per DB (consistent snapshot) | nightly 02:30 UTC (`sbam-backup.timer`) | read back from the repository and re-hashed after every upload |
| Volumes `sbam_storage` (uploaded files, **generated code bundles**, tests) and `sbam_cognee_data` | `backup.sh` → tar via a network-less container | same set | same |
| OpenBao (the vault) | `ops/backup/vault-backup.sh` → fsfreeze + LVM snapshot of the **encrypted** LV, streamed to restic (tag `vault-lv`) | weekly Sun 03:20 UTC (`sbam-vault-backup.timer`) | read back and re-hashed; no plaintext ever written; restore needs the LUKS passphrase |
| `/etc` (incl. `/etc/sbam/secrets`, `/etc/digibull`), `/home` (compose `.env`, edge Caddy config and ACME state, CubeSandbox `secrets/` and `state/`, monitoring data, infra repo) | host-level restic (`digibull-backup`, nightly) | nightly | by that job's own `restic check` (weekly subset) |
| CubeSandbox guest image (13 GB qcow2) | **deliberately not backed up** (now excluded from `digibull-backup`) | | see below |
| Regenerable: `clamav_db`, `web_node_modules`, `web_next`, `promptfoo-jobs`, `toolchain-jobs`, the local `registry` | not backed up | | rebuilt by `make up`/images |
| Other workloads' VM disks (`/home/admin/digishell-vm*`, 40 GB raw each) | copied **live** by the host-level job | | **not crash-safe** (not mine; owners should decide: stop-and-copy with `digibull-vmctl stop`, or exclude) |

Retention: every set of the last 30 days plus the newest (`backup-prune.sh`, daily 04:10 UTC, `sbam-backup-prune.timer`). The size on disk is 235 MB for the first two snapshots (the 8 GiB vault image compresses to almost nothing).

### Why the guest image is not backed up (and how it is recovered)

A running guest's disk copied from the host is not a consistent image. A supported consistent copy needs the guest stopped (37 s to restart, sandboxes lost) or a QEMU block-layer snapshot, and everything in it is reproducible: CubeSandbox is installed
by `cubesandbox-host.sh bootstrap && install`, the upstream commit is pinned (`fea5e749`, shown by `preflight`), and templates are rebuilt from the release (`template`, ~16 s each). What is *state* lives outside the image: principals, ledger, template state, tokens, ssh key
(`$CUBE_HOST_ROOT/secrets`, `state`), all in the host-level job. Recovery of the sandbox service = restore those, then the install steps (minutes), and `ops/cubesandbox/acceptance.sh`.

## Secrets of the backup system (owner action)

Two secrets exist only on this server, in `/etc/sbam/secrets/` (root, 0400): `backup_repo_password` (the restic key: **without it no backup can be read**) and `backup_rest_password`. A copy of `backup_repo_password` must be kept **offline** (password manager):
`sudo cat /etc/sbam/secrets/backup_repo_password` at your own terminal. I did not display or copy them. `/etc/sbam-backup/keys/sbam-dev.password` is the same key for retention. The LUKS passphrase is a separate secret held by its owner.

## Restoration

| Need | Command | Notes |
|---|---|---|
| Prove the newest set restores | `sudo ops/backup/verify-restore.sh` | restores **from the encrypted repository**, checks `manifest.json`, restores the 5 DBs into a throwaway network-less PostgreSQL, compares table counts with live. 2026-12-04: ALL MATCH (sbam 58, temporal 40, temporal_visibility 3, keycloak 101, langfuse 0 tables); RPO 47 s, restore 12 s |
| Full drill on a clean VM | `scripts/restore-drill.sh` (monthly, E16.5) | refuses to run next to live SBAM volumes: needs another machine or a fresh host |
| One database | `restic dump <set> /data/<set>/sbam.dump | docker exec -i … pg_restore -d sbam` | |
| Vault | `restic dump --tag vault-lv latest sbam_secure.img | dd of=/dev/<new LV> bs=4M`, `cryptsetup open`, mount, `systemctl start bam-vault` | needs the passphrase and authorization; never on a shared host without both |

## Offsite / independent copy: options (decision needed)

**What exists in OCI (read-only `oci` CLI on this host, region ap-mumbai-1, 2026-12-04):** one running instance `bam-edge` (`VM.Standard.E2.1.Micro`, 1 OCPU, 1 GB, 50 GB boot volume), no block volumes, no buckets, 1 VCN, month-to-date cost 0.
Always Free limits ([Oracle's reference](https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm)): 200 GB of block storage shared with boot volumes (so ~150 GB is unused), 20 GiB of Object Storage (an older page lists 10 GB tiers: check the console), Ampere A1 up to 4 OCPU / 24 GB in total, and a second Micro.
Always Free compute can be reclaimed when idle; confirm the account's policy before relying on a VM that does little else.

Data now: ~20 MB per set (dedup keeps nightly growth small) plus an 8 GiB vault image that compresses to ~230 MB. Plan for ≤ 5 GB for months, ≤ 20 GB for a year at current volumes.

| Option | Independent of this server? | Cost | Security | Recovery | Verdict |
|---|---|---|---|---|---|
| A. Second disk / USB on this server | no (same chassis, power, host root) | hardware | restic-encrypted | fast | **not DR**; protects only against NVMe failure |
| B. The owner's laptop (`archlinux`, tailnet) as another rest-server | yes, probably another place | none | client-side encrypted; depends on the laptop being on | ad hoc | stopgap |
| C. OCI Object Storage via restic's S3 backend (new bucket, ap-mumbai-1) | yes (different provider, host and building) | free within 20 GiB | client-side encryption; **IAM user with create/read but no delete**, bucket retention rule for immutability; restic `prune` then needs a separate credential or lifecycle rules | internet download; nothing to operate | simplest to run, no VM; prune/immutability design needs care |
| D. rest-server (the E16 design: `compose.backup-host.yaml`) on a **new** private Ampere A1 VM with a ≤150 GB free block volume, no public IP, reached over WireGuard | yes | free within limits | same append-only model as today; no internet exposure | fast over WireGuard | identical tooling and drill; needs a new VM, a WireGuard peer on the hub (`bam-edge`) and the reclaim policy check |
| E. A volume on `bam-edge` itself | partly (a different site), but it is the **internet-facing** host | free | puts backups on the most exposed machine | fast | not recommended |

**Recommendation: C if you want the least to operate, D if you want the same tooling and append-only guarantee as the local repository.** Both are free at this size. Either way: a second restic repository run after the local one
(`backup.sh` already takes `BACKUP_HOST`/`BACKUP_USER`; S3 needs a small wrapper because `backup.sh` is written for rest-server), a restore proof from it, and an offline copy of the restic key.
**Owner-side:** approve creating the OCI resource (bucket + IAM user, or a VM + volume) and its credentials; I did not create anything in OCI.

## Operations

- Status: `tail -1 /var/lib/sbam-backup/log.jsonl` (`"result": "OK"`), `systemctl list-timers 'sbam-*'`, `cat /var/lib/sbam-backup/last_success`.
- A failed set is logged (and alerted if `SBAM_ALERT_WEBHOOK_URL` is set in `/etc/sbam/backup.env`: not set yet).
- Moving the repository to another host is a copy of `/srv/sbam-backup` plus the TLS CA and the two secrets; clients only change `BACKUP_HOST`.
