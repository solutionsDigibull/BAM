# RED packet: tenant-scoped rows in `temporal_runs` (masters scan ownership defect)

**Defect (tester, live, 2026-12-14).** `POST /admin/master-documents` (tenant-wide masters upload) returns 500: `masters/scans.py` uses
`TENANT_SCOPE_PROJECT = UUID(0)` as the project id, so `_start_masters_scan` inserts a `temporal_runs` row whose
`fk_temporal_runs_tenant_project` (0090/0091) needs a real project. The domain model says a masters upload is TENANT-level: no project.

**Rejected:** a fake/sentinel project row; dropping or weakening the FK; running it under an arbitrary project.

**Already approved precedent in this codebase.** 0111 (RED-approved) made `job_run_grants.project_id` nullable for TENANT_DURABLE and
USER_ATTRIBUTED runs, relying on the composite FK being MATCH SIMPLE (skipped when project is NULL) with the tenant-only FK
(`fk_*_tenant_id_tenants`) still pinning the tenant; the policy catalog already has the class `_TENANT_OR_PROJECT`
(master_documents, master_entries, rule_settings: "NULL never means all projects and never a wildcard tenant row"). The run mirror
(`temporal_runs`) is the other half of that run: grant and mirror row are created in one transaction, so the mirror must be able to
say the same thing.

## Proposed DDL (migration 0118_temporal_runs_tenant_scope, down 0115; 0116 finance and 0117 reconciler stay reserved)
```sql
ALTER TABLE sbam.temporal_runs ALTER COLUMN project_id DROP NOT NULL;
-- only the reviewed tenant-level run type may be tenant-scoped; every other run keeps requiring its project
ALTER TABLE sbam.temporal_runs ADD CONSTRAINT ck_temporal_runs_tenant_scope_type
  CHECK (project_id IS NOT NULL OR type = 'MastersScan');          -- exact workflow type name verified in code
-- unchanged and still enforced: fk_temporal_runs_tenant_id_tenants (tenant always pinned),
-- fk_temporal_runs_tenant_project (MATCH SIMPLE: checked whenever project_id is not NULL).
```
Policy catalog: move `temporal_runs` from `_PROJECT_DOMAIN` to `_TENANT_OR_PROJECT` (same RLS shape as master_documents: tenant is
always the barrier; a NULL project never widens a project-scoped reader, which compares `project_id = ctx.project_id`).
No new routine, grant or role. Downgrade refuses while tenant-scope rows exist (as 0111).

## Code (same branch)
`TemporalRunRepository` accepts a tenant-only context; `masters/scans.py` and `ingest/masters_scan.py` pass `None` for the run row
and keep `TENANT_SCOPE_PROJECT` only as the STORAGE path segment (storage layout unchanged, not a database identity).
Run listing/status for projects keep filtering by `project_id = ?` (NULL never matches).

## Tests
PG: tenant-scoped insert of a MastersScan run succeeds; same for another type is refused by the CHECK; tenant mismatch refused by
the tenants FK; project reader never sees NULL-project rows; cross-tenant reader never sees them; fresh and upgrade paths.
