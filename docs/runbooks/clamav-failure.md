# ClamAV is down or its signatures are stale (E16.6)

Issue E16.6 (#145); scan step E4.3 and #62 (`server/workers/sbam_workers/ingest/scan.py`, `clamd.py`). **Written, not drilled.** Whether a restart makes the `clamav` image refresh its signatures is the image's own behaviour (`clamav/clamav`, digest-pinned in `compose/compose.yaml`) and is not exercised by this repo's tests; confirm it at the first drill.

## How the scan fails safe

`worker-ingest` streams every stored upload to `clamd` (`CLAMAV_HOST=clamav`, port 3310). Before a scan it asks clamd for `VERSION` and refuses when the signatures are older than `CLAMAV_MAX_SIGNATURE_AGE_HOURS` (default 48): the activity fails retryably and **nothing is read**. No verdict is an error, never a pass. After the last failed attempt the workflow runs `mark_scan_failed`: the document version goes `SCANNING -> SCAN_FAILED` (`scan_status = SCAN_FAILED`, event `scan_unavailable`). An infected file is `REJECTED` (code `MALWARE`) and copied to quarantine; that is a verdict, not this runbook.

## Symptoms

- Grafana alert `sbam-clamav-signatures-stale`: signatures older than 24 hours, or their age is not reported (the metric `sbam_clamav_signature_age_seconds`, from the `obs` profile). The scan itself refuses at 48 h, so the alert is the early warning.
- Documents in `SCAN_FAILED`; the FDE sees the scan failed and a Retry action.
- `clamav` shows unhealthy or restarting in `docker compose ps`. Its first start takes minutes (the first freshclam download; `start_period: 300s`), and `worker-ingest` waits for it to be healthy.

## Impact

New uploads cannot pass the scan, so they stop before parsing. Existing parsed documents, builds and everything downstream are not affected. Nothing is lost: the file stays in storage and its version is retryable.

## Diagnosis

```bash
C="docker compose --env-file compose/.env -f compose/compose.yaml -f compose/compose.override.yaml"
$C ps clamav worker-ingest
$C exec clamav clamdcheck.sh                 # the healthcheck of the service
$C logs --tail=200 clamav                    # freshclam download errors, clamd start errors
$C logs --tail=200 worker-ingest             # "signatures older than ..." or connection errors
$C exec postgres psql -U sbam -d sbam -At -c "select state, scan_status, count(*) from sbam.document_versions group by 1,2 order by 3 desc"
```

| Evidence | Cause |
|---|---|
| freshclam errors in the `clamav` log (DNS, timeout, 403) | No route to the signature mirrors. `clamav` is on `sbam_edge` only for updates: check the host's outbound access |
| `clamav` healthy but the worker log says the signatures are too old | The update has been failing for more than 48 h |
| `clamav` restarting or out of memory | Resource or volume problem: `docker volume inspect sbam_clamav_db`, `disk-full.md` |
| worker cannot connect to `clamav:3310` | The service is down or the networks differ (compose project name) |

## Fix

1. **Get the signatures current.** Restart the service so it updates on start: `$C restart clamav`, then wait for healthy (`$C ps clamav`). If the update still fails, fix the outbound access, then restart again. The signature database lives in the volume `clamav_db`; do not delete it unless a corrupted database is proven (a fresh download takes minutes and needs the same access).
2. **Retry the documents.** Once healthy, the FDE presses Retry on each `SCAN_FAILED` document (`POST /api/v1/projects/{p}/documents/{document_id}/retry`, 202 with a run; the version goes back to `SCANNING`). No other action is needed.
3. **Do not weaken the check.** Raising `CLAMAV_MAX_SIGNATURE_AGE_HOURS` or skipping the scan to clear a backlog is a security change: only the platform owner may do it, with a recorded reason and an end date, and never in production for longer than the incident.

## Verification

- `$C exec clamav clamdcheck.sh` succeeds and `$C ps clamav` is healthy.
- `sbam-clamav-signatures-stale` clears; the signature age is back below 24 h.
- A retried document reaches `PARSING` or `PARSED`; no document remains in `SCAN_FAILED`. Proof the scanner still detects: the EICAR fixture (`server/tests/fixtures/malware/`, stored split so no antivirus fires on the repo) is rejected as `MALWARE` (test only; never upload it to a shared environment unannounced).

## Escalation

Platform owner (D2, ingestion). A document that was read or parsed without a scan is a security incident: open an entry in `docs/security/findings-register.md`.

## Drill (open)

Not run. Proposal for staging: block the signature mirrors for the `clamav` service until the age passes the limit (or set a very small `CLAMAV_MAX_SIGNATURE_AGE_HOURS` on a test environment), upload a file, confirm `SCAN_FAILED` and the alert, restore access, press Retry, confirm the document parses. Record the result in the release PR.
