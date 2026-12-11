# Exact tenant/project lineage (M2)

Migrations `0090_scope_lineage_not_valid` (stage 1) and `0091_scope_lineage_validate` (stage 2).

## What is enforced by the database
* Every `TenantOwned` table: `tenant_id → tenants.id ON DELETE RESTRICT` (also `master_snapshots`,
  `master_entry_versions`, `notification_outbox`).
* Every project-owned table: composite `(tenant_id, project_id) → projects(tenant_id, id) RESTRICT`
  (added automatically by `ProjectOwned.__init_subclass__`, explicitly for the nullable-project tables).
  Nullable `project_id` is MATCH SIMPLE: NULL means a tenant-level row and is not checked.
* Parent/child lineage: `(tenant_id[, project_id], child_ref) → parent(tenant_id[, project_id], id)` for
  44 references (workflows, sub-skills, SOW/knowledge/manifest versions, tests, gates, documents,
  user references of threads, notifications, upload reservations and project members).
  Parent-side keys are `UniqueConstraint(tenant_id[, project_id], id)` via `scope_key()`.
* `sows.current_version_id` / `approved_version_id` → `sow_versions` use DEFERRABLE INITIALLY DEFERRED
  (mutual reference; `use_alter`).

## Deliberate exceptions (`tests/unit/test_scope_lineage.py::TENANT_FK_EXCEPTIONS`)
`audit_log`, `account_approvals`, `identity_provisioning_operations`: nullable tenant or history that must
outlive the tenant lifecycle; platform scope is typed, never a wildcard. Financial ledgers already carry their
own `RESTRICT` tenant keys.

## Known limits
* Tables with a nullable `project_id` (`master_entries`, `master_documents`, `notifications`, `rule_settings`)
  can reference a project-bound parent from a NULL-project row; the database cannot express "same
  nullable project" with MATCH SIMPLE, so those parent references are tenant-exact (master entry/version,
  master document/entry) or skipped when project is NULL (notifications → workflow).
* Existing scalar foreign keys are retained. Removal would only be equivalent where the scalar FK has the
  same `ON DELETE` as the composite; that clean-up is a separate, later, reviewed migration (extra FK
  check per insert is the accepted cost).
* Polymorphic or externally-keyed references (`certifications.subject_id`, `temporal_runs.subject_id`,
  `*.run_id`) are not foreign-keyed.

## Operating the migrations
Stage 1 scans for violating rows first and refuses without repairing anything (the error names constraints, not
rows). It then adds keys and `NOT VALID` constraints (new writes checked immediately). Stage 2 validates
(`SHARE UPDATE EXCLUSIVE`; writers continue). For a large database run `alembic upgrade 0090_scope_lineage_not_valid`,
then later `alembic upgrade head`. Downgrade of 0091 is a documented no-op (stricter state kept); 0090 drops
exactly the constraints it added.

## Correction: `code_attempts.manifest_id` (0107, #1497)
0090 pointed `fk_code_attempts_manifest_scope` at `workflow_manifests`; the workers store `sub_skill_manifests` ids there.
`0107_code_attempt_manifest_fk` adds `scope_key()` to `sub_skill_manifests` and re-creates the key against it, validated in
the same step (one small table, orphan scan first; a `manifest_id` with no manifest in its tenant and project refuses the upgrade
without repair). Its downgrade restores the old key NOT VALID, since rows written under 0107 cannot validate against the old target.
