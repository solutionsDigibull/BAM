# RED CANDIDATE — SF-F4 platform Filetype import without a tenant session (branch `candidate/sf4-filetype-platform-read`, NOT landed)

Owner approved option A (2026-12-13); independent review mandatory (new SECURITY DEFINER routines + EXECUTE grants).

* `bam_platform.filetype_current_v1(issuer, subject, sid)` STABLE, definer, owner `bam_platform_owner`, fixed search_path, PUBLIC revoked, EXECUTE to the operator-session LOGIN only.
  Calls `operator_authorize_v1` first (current operator authority verified INSIDE SQL). Returns `(row_label, version, payload)` of the newest stored version of every row
  that has one — no hardcoded count (the importer merges with the shipped rows). No table SELECT is granted to the login (owner already holds it from `admin_ddl`).
* `bam_platform.filetype_quarantine_v1(issuer, subject, sid, sha256, signature, quarantine_key)` VOLATILE, same grants: the ONLY new write. **Finding:** the importer's malware path
  (`masters/importer.py::_scan`) wrote `MASTERS_IMPORT_REJECTED` through the request session with `tenant_id=None` — impossible for a tenant-less super-admin and a cross-scope write
  from a tenant principal. It now writes ONE platform audit row (`FILETYPE_IMPORT_REJECTED`, tenant NULL = the explicit platform branch, ids + signature name, no content) after authorizing.
  The bytes stay under the platform storage scope (all-zero tenant/project). No tenant context is fabricated.
* `filetype_import_v1` was already in `ADMIN_WRITE_SIGNATURES` and granted to the operator-session login by `admin_grants` (confirmed; no new grant for it).
* Route `POST /admin/filetypes/import` keeps `super_admin()`; with the operator channel configured it opens NO tenant session (`session: Db` dependency removed); development without the channel keeps the legacy session path.
* Tests: PG `test_platform_admin_authority_postgres.py` fa06 (newest versions, operator-only: never-admitted / tenant user / revoked session refused), fa07 (quarantine = one platform audit row only for an admitted operator; bounded shape), fa08 (EXECUTE for the operator-session login alone; PUBLIC none; no table privilege); API `test_sff4_*` (no tenant session is ever opened); existing fa01-05 + 12 import tests pass.
* Activation gate (`platform_admin_authority_problems`) covers the new signatures automatically (ADMIN_WRITE_SIGNATURES).
