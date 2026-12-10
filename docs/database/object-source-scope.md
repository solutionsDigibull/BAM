# Existing object-source scope anchors

Local conditional0086_object_source_scope follows the coordinated0085 auth schema. It is
not published or activated. It adds no tables, blob operations, routes or authorization.

Existing artifacts, documents and document_versions gain UNIQUE(tenant_id,project_id,id)
keys so future object references can use concrete typed, scope-bound foreign keys. Artifacts
and documents gain composite Project foreign keys with RESTRICT deletion; document versions
reference the scoped Document, giving a transitive Project root. Document parent references
also bind tenant/project and retain nullable parent_document_id with MATCH SIMPLE. Normal
root documents remain valid. Existing scalar foreign keys, parent_not_self, UUIDs, freeze
triggers, state values, blob keys/hashes and other fields remain unchanged.

The three unique indexes are global indexes on these tables, not an index or database per
tenant. They do not themselves make identity/scope immutable or prove actor authorization.
Existing single-column child indexes remain available; no new pool or workload allocation
is inferred from constraint validation. Private visibility, scan/publication gates, object
holds/delete generation and all-writer enforcement remain later D07/D08 work.

The sole migration path is bounded and transactional: acquire Tenant, Project, Document,
DocumentVersion and Artifact ACCESS EXCLUSIVE locks with NOWAIT; validate unfiltered plain
UUID shapes, parent contracts, row budgets, existing-name conflicts and complete parent
scope before creating any constraints. Busy, orphan, mismatch, nullable/type drift, inherited
layout, reserved-object collision or unexpected scoped FK refuses without adoption/repair.
The 10,000-row per-table limit is a validation budget, not supported tenant capacity.
Caller settings restore after success; savepoint rollback restores them on failure.

Downgrade removes only the seven new constraints, preserves records and old scalar FKs and
never uses CASCADE. It explicitly weakens isolation. A later consumer dependency must cause
PostgreSQL to refuse the drop; operators must roll back such consumers in dependency order.
No data reset, key rewrite or automatic reconciliation is part of either direction.

Other sources are not silently mapped: master_documents supports tenant-level NULL project
scope, represented by the existing zero project UUID only in its legacy storage key. It is
not a real Project root and is excluded from this slice. Typed master/derived/run/export
references need their own current-source contracts. No parallel object authority is created.

Qualification: 75 selected tests PASS28.56s (46unit/SQLite/catalogue +29actualPG), including
ten new0086 PostgreSQL cases: canonical upgrade/drift/roundtrip, retained frozen metadata,
four existing scope-mismatch refusals, NOWAIT, index collision, nullability drift, missing
parent contract and a real10,002-artifact row-budget refusal. Earlier failed frozen-row
UPDATE probe is retained; it was corrected to insert a separate unfrozen scope probe, never
weakening the existing freeze guard. All owned scratch resources were removed.

Full make check and broad integration are not claimed. Auth's old0085-only head tests need
the auth-owned d1b72f1e successor-composition delta before current combined qualification;
it has not yet been selected here. Formal D2/D3 schema review, exact0086 review and all hosted
or production activation gates remain outstanding. No live DDL is authorized.
