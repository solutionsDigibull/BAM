# The disk is full (E16.6)

Issue E16.6 (#145); E16.6-T04. **Written, not drilled:** the fill-to-95 percent drill needs a real staging VM. How a volume is enlarged depends on where the VM runs, which this repository does not decide; that step is marked open below.

## Where data lives

Named volumes of the `sbam` Compose project (`compose/compose.yaml`): `pgdata` (PostgreSQL, including Temporal's and Keycloak's databases), `storage` (uploads, derived files, OKF, code, tests, exports; written by `worker-ingest` and read by others), `cognee_data`, `clamav_db`, `toolchain-jobs`, `promptfoo-jobs`. Backups are made on the VM by `scripts/backup.sh` and kept on a separate backup host (`backup-restore.md`).

## Symptoms

- Grafana alert `sbam-disk-usage`: a filesystem above 80% for 2 minutes ("Storage, Postgres or Docker volumes may stop accepting writes").
- Storage reads and writes through the API fail with 503 `SERVICE_UNAVAILABLE` ("Storage is unavailable; retry later"): `StorageBackend` maps an `OSError` to it (`server/api/sbam_api/storage/local.py`).
- A build step that stores code or tests fails on a storage error (`server/workers/sbam_workers/build/assemble.py` leaves the row untouched and counts it).
- PostgreSQL stops accepting writes or restarts; `/health/ready` answers 503 (`curl -s http://127.0.0.1:${API_PORT:-8000}/health/ready`).
- `sbam-backup` fails (`pg_dump` or the volume snapshot) when there is no room to stage the set.

## Impact

Uploads, builds and anything that writes stop first; a full database disk stops the platform. Data already written is intact. Frozen, certified artifacts are immutable and are not changed by this incident.

## Diagnosis

```bash
df -h                                         # the host: which filesystem is full
docker system df -v                           # images, containers and volumes by size
docker volume ls --filter label=com.docker.compose.project=sbam
C="docker compose --env-file compose/.env -f compose/compose.yaml -f compose/compose.override.yaml"
$C ps                                         # what is unhealthy or restarting
$C exec postgres df -h /var/lib/postgresql/data
```

On a deployed VM `C` is the release folder's overlay (see `temporal-stuck-workflow.md`, "Names used below"). Decide what grew: images and build cache (`docker system df`), Docker logs, the `storage` volume, or `pgdata`.

## Fix

Free space first, with the least risk; only then change capacity.

1. **Reclaimable Docker data, no SBAM data:** `docker image prune` (unused images) and `docker builder prune` (build cache). Do not run `docker volume prune` or `docker system prune --volumes`: they can delete named volumes. `make reset CONFIRM=yes` deletes every volume and is never a fix.
2. **Old release folders** under `/opt/sbam/releases/` that are not `current` or the previous release can be removed by the platform owner (`deploy.md` lists the layout). Keep the previous release: it is the rollback.
3. **Backups:** the VM cannot prune its own sets (the backup host is append-only); retention runs on the backup host with `scripts/backup-prune.sh` (platform owner). A failed backup stages nothing permanent; see `backup-restore.md`, "When a backup failed".
4. **Expand the volume or disk (open: needs the staging and production VM's disk layout).** The repository has no command for this and none is invented here. Fill in this step, with the exact provider commands, at the first drill on staging, then record it in `docs/uat/readiness-checklist.md`.
5. After space is back, restart anything that stopped: `$C up -d` (it does not recreate healthy services).

## Verification

`df -h` below 80% on every filesystem; `sbam-disk-usage` clears; `/health/ready` is 200; a test upload through the workbench is accepted; the next `sbam-backup` run ends `"result": "OK"` (`tail -1 /var/lib/sbam-backup/log.jsonl` on the backup host).

## Escalation

Platform on-call. If PostgreSQL did not shut down cleanly, check that it recovers before anything else is started, and consider `backup-restore.md` only if it does not.

## Drill (open)

Not run. E16.6-T04 asks for: fill a volume to 95% on staging; writes return 503; the runbook expands the volume; the service recovers. It needs real staging and a person; leave it open in the readiness checklist until a dated record exists.
