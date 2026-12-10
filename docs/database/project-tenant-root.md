# Project tenant-root corrective constraint (D04)

Local source-only coordinated revision `0084_project_tenant_root` follows current canonical
`0083_project_member_scope`. No other task reserves a parallel0084. Recheck/merge fresh
upstream and reallocate before any future publication; private accounting0084–0088 ancestors
are not included. No live DDL, reset, repair or purge is authorized by this implementation.

Add exactly `projects.tenant_id -> tenants.id ON DELETE RESTRICT`, constraint name
`fk_projects_tenant_id_tenants`, and the matching SQLAlchemy metadata. Retain existing IDs,
versions/state, scalar project/user member FKs, composite member FKs, uniqueness and CASCADE
behaviour. This establishes a retained tenant root; it does not itself authorize a caller,
serialize current Tenant.ACTIVE/grants or make tenant reassignment/frozen lineage safe.
The owning joined command and all-writer protocol remain mandatory before caller activation.
No identity/User/authentication model is edited by this slice.

One small-table transactional execution path: explicit maintenance-only savepoint, trusted
search_path,1s lock/30s statement limits, Tenant then Project ACCESS EXCLUSIVE NOWAIT.
A busy second table refuses immediately; the savepoint rollback releases earlier locks and
local settings without masking the original error. Success restores caller local settings.
Never invoke from a request transaction already holding business/domain locks.

Before ADD FK: require actual nonnullable UUID keys on plain noninherited tables, an
unfiltered maintenance scope, no unknown pre-existing tenant-root FK/name, at most10,000
rows per scanned table, then no orphan root. The count bound is only a migration validation
budget, not a customer/tenant capacity limit. Large scopes require a separate measured
operational migration review; there is no automatic concurrent-index/NOT VALID recovery
branch. Orphans refuse; no rows, IDs, statuses or types are guessed, moved or deleted.
PostgreSQL remains the authority for FK validation and exact rollback.

Upgrade/failed-upgrade/downgrade tests must preserve counts/IDs and existing member edges.
Downgrade drops only this FK and explicitly weakens integrity; it is not a data restore or
security-equivalent rollback. New runtime writes could create orphans after downgrade.
Live use of either direction requires approved scope/drain/backup/validation and rollback.
Full canonical Alembic replay, actual role/RLS/lock/duplicate cascade paths and owner review
are separate acceptance evidence; SQLite metadata enforcement is not that evidence.
