# Ingest activities: idempotency inventory (DF-15, #1425)

Temporal runs every activity **at least once**: an attempt can do its work and then die (worker crash,
timeout) before Temporal records the result, and the retry runs the same input again. Each activity must
therefore leave the same rows, files, state, audit rows and paid calls whether it runs once or twice
(`.claude/rules/temporal.md`). This page records, for every activity in
`server/workers/sbam_workers/ingest/`, what it writes and why a second run is safe. Review date: 2026-12-04.

## The guards these activities rely on

- **Content-addressed storage.** Keys are `<tenant>/<project>/[<wf>/]<kind>/<sha256>`
  (`api/sbam_api/storage/base.py`): the same bytes always land on the same key, so a re-put overwrites with
  identical content.
- **State-machine idempotency keys.** `apply_transition` / `apply_create` with an `idempotency_key` replay
  the earlier result and write nothing (`api/sbam_api/state_machine/service.py`), backed by the unique key
  `(tenant_id, entity_type, entity_id, idempotency_key)` on `audit_log`. Ingest keys are `{run_id}:<event>`.
- **"Already done" guards.** Each step reloads the row and returns the stored outcome when the version is
  already past its step (PARSED, SCAN_FAILED, detected type set, ...).
- **LLM replay cache.** Paid OCR / relevance calls are keyed by run, activity and page; a SUCCEEDED call is
  never paid again (`workers/sbam_workers/llm/client.py`, `api/sbam_api/llm/repository.py`).
- **System runs (new, DF-15).** The cleanup and sweep jobs have no tenant; their one audit row per run now
  has a stable `entity_id` (from the workflow run id) and key `result`, checked before writing, because a
  unique index treats NULL tenants as distinct (`api/sbam_api/ingest/repository.py`).

## Inventory

Verdict: **safe** = a second run (after a full or a partial first one) leaves the same state.
**fixed** = was unsafe, fixed in #1425.

| Activity | File | Writes | Why a repeat is safe | Twice test |
|---|---|---|---|---|
| `register_attachments` | `attachments.py` | uploads (content key), documents + versions (uuid5 child id), audit, outbox | the child version exists, so it is skipped | `test_attachments.py` |
| `finish_attachments` | `attachments.py` | parent `parse_report` warnings | replaced, never appended | `test_attachments.py` |
| `cleanup_abandoned_uploads` | `cleanup_activities.py` | staged files, reservation rows, `UPLOADS_CLEANED` | **fixed**: one audit row per run (stable id + key) | `test_df15_cleanup_retried_after_it_committed_writes_one_audit_row` |
| `sweep_derived_files` | `derived_sweep.py` | derived files, `DERIVED_FILES_SWEPT` | **fixed**: one audit row per run (stable id + key) | `test_df15_a_retried_sweep_with_a_failure_audits_once` |
| `scan_and_import_masters` | `masters_scan.py` | master entries / documents, report file, outcome audit | **fixed**: the import and the DONE outcome commit in one transaction (`import_workbook(commit=False)`); a stored outcome is returned on retry | `test_df15_a_crash_before_the_outcome_rolls_the_import_back_and_the_retry_redoes_it`, `test_n02b_t02_a_retried_activity_returns_the_stored_outcome` |
| `fail_masters_scan` | `masters_scan.py` | FAILED outcome (keyed), pending file delete | stored outcome returned | `test_n02b_masters_scan.py` |
| `parse_master_document` | `master_documents.py` | derived files, PARSED/FAILED + audit (one commit) | done guard returns early | `test_master_document_parse.py` |
| `mark_master_document_failed` | `master_documents.py` | FAILED + audit | done guard | `test_master_document_parse.py` |
| `ocr_master_document` | `master_ocr.py` | paid OCR per page, derived files, PARSED + audit | done guard; read pages hit the replay cache | `test_master_document_ocr.py` |
| `ocr_document` | `ocr.py` | paid OCR per page, derived files, keyed transition + audit | done guard; read pages hit the replay cache | `test_ocr.py` (retry does not re-ask read pages) |
| `mark_ocr_failed` | `ocr.py` | PARSED/PARSE_FAILED + audit, `DOCUMENT_OCR_UNAVAILABLE` | **fixed**: the gap row is written in the commit that finishes the version (`AuditNote`), so a crash cannot keep one without the other | `test_df15_mark_ocr_failed_twice_records_the_gap_once`, `test_df15_the_gap_is_written_with_the_finish_so_a_crash_leaves_neither` |
| `parse_document` | `parsing.py` | derived files, keyed transition + audit (one commit) | done guard; same keys rewritten | `test_parsing.py` |
| `mark_parse_failed` | `parsing.py` | keyed `parse_failed` transition | state guard | `test_parsing.py` |
| `list_purgeable_documents` | `purge_activities.py` | read only | n/a | n/a |
| `purge_document` | `purge_activities.py` | storage deletes, cache purge, keyed `purge` transition + audit | missing keys are fine; transition replays | `test_purge_deleted.py`, `test_document_retention.py` |
| `score_relevance` | `relevance.py` | paid relevance call, `relevance` column | same goal hash returns early | `test_802_relevance_scoring.py` |
| `parsed_documents` | `relevance.py` | read only | n/a | n/a |
| `scan_clamav` | `scan.py` | keyed scan transitions, quarantine (content key), original delete | stored verdict returned and the cleanup finished | `test_scan.py` (second run does not rescan) |
| `mark_scan_failed` | `scan.py` | keyed `scan_started` / `scan_unavailable`, SCAN_FAILED | **fixed**: a version already in state SCAN_FAILED returns its outcome (it used to raise NotScannable and fail the run); keyed on the state, so a new run after an FDE retry is still marked | `test_df15_mark_scan_failed_twice_returns_the_same_answer_and_writes_nothing`, `test_df15_a_new_run_after_an_fde_retry_is_still_marked_failed` |
| `start_waiting_ingestions` | `start_waiting.py` | Temporal start (USE_EXISTING), run mirror (deduped), started-at | nothing waiting on a retry | `test_start_waiting.py` |
| `ingest_documents` | `stubs.py` | none | pure | n/a |
| `detect_type` | `type_detection.py` | detected type + audit (one commit) or keyed rejection | done guard | `test_type_detection.py` |

That is all 22 activity definitions under `ingest/` (`grep -c '@activity.defn'`).

## Known limits (accepted, not fixed here)

- **Counts after a partial cleanup or sweep.** The cleanup commits per chunk and the sweep deletes files
  before its audit row; if an attempt dies after deleting and before the row, the retry's row counts only
  what the retry did. Nothing is duplicated or left inconsistent; only the counts of that one row are low.
- **Quarantine audit on an infected masters upload.** It is committed before the scan's FAILED outcome, so a
  crash between them writes it twice on the retry (rare; the quarantine file uses the same key).
- **`documents.attach` from a masters scan.** A retry after a crash reports `created: false` for a document
  the first attempt created. The data is right; only that flag in the outcome is.
- **Paid OCR pages that failed schema checks** are asked again on a retry (no SUCCEEDED row exists for them).
- **Strays before a commit** (uploads or derived files put before a crash) are removed by the daily
  `SweepDerivedFiles`; `uploads/` strays are not swept.

Build and the remaining worker modules are reviewed in their own follow-up issues.
