# D05 policy/ACL coverage catalogue and privilege plan

Local-only, maintenance-only. Importing these modules grants, revokes and installs nothing.

## Catalogue (`tenancy/policy_catalog.py`)
The 60 canonical-source `sbam` model tables are classified with the scope columns the models actually declare
(`tenant_id`, `project_id`, `user_id`; `tenants.id`; none for `rate_windows`, `revoked_sessions`
and the three platform catalogs). `tests/unit/test_policy_catalog.py` fails if a discovered model table is
unclassified, an expected table is not discovered, a locator is not a real column, or a real
scope/owner column is undeclared. Unknown, non-`sbam` and frozen prototype relations
(metering/expense/placement) raise `UnclassifiedRelationError`; no prototype deployment is inferred here.

| Class | Reviewed exposure purposes | Independent gates |
| --- | --- | --- |
| tenant_domain | read, job, command | tenant barrier (+ project authorization if project-scoped, + actor contract if user-scoped) |
| private_actor | private only | tenant barrier + trusted actor/recipient contract |
| security_authority | none until owner review | guarded authority procedure |
| audit | read | tenant barrier; NULL tenant is a platform branch, never a wildcard |
| derivative | job, command | tenant barrier |
| platform_catalog | read, job, command | reviewed publisher; no tenant barrier possible |

No generic tenant LOGIN has raw SELECT/DML on any table. Tenant RLS is not actor/private access.

## Privilege plan (`tenancy/privilege_repository.py`)
`PrivilegePlan` names exact owners (NOLOGIN), revoke roles, catalogue relations and reviewed
view/routine exposures. `sbam_app`, `sbam`, `postgres`, `public` and `bam_guard_owner` are never
targets. PUBLIC is touched only when `revoke_public` is set, only for listed relations.

* `validate_plan` (pure): identifiers, catalogue membership, purpose intersection, named actor
  contract (never an invented UUID/GUC), explicit view columns, signature syntax.
* `apply_privilege_plan`: caller-owned maintenance transaction + savepoint. Refuses unsafe
  roles (super/BYPASSRLS/CREATEROLE/CREATEDB/REPLICATION, membership, owned objects), unregistered
  or wrong-purpose LOGINs, non-allowlisted owners, unclassified live relations, missing
  restrictive `bam_fixed_scope` barrier, views that are not `security_barrier`, are
  `security_invoker`, or depend on unreviewed relations, routines that are overloaded, not
  SECURITY DEFINER, lack an exact `pg_catalog,pg_temp` search_path, or read GUC/role-switch
  authority. It then revokes raw table/column/sequence rights, schema CREATE and default ACLs
  for the plan, grants exact view columns / routine EXECUTE (PUBLIC EXECUTE revoked), and runs
  `audit_privileges` (effective `has_*_privilege`, so PUBLIC/inheritance are included); any
  violation rolls everything back.
* Granted roles also get no EXECUTE on any other `sbam`/`bam_guard` routine except
  `bam_guard.tenant_binding()`.

## Review hardening (aa12c6 findings on 0d3d56d9)
* Default ACLs: both `IN SCHEMA` and global scopes are revoked for each allowlisted owner
  (tables, sequences, functions, types); `revoke_public` requires every owner handled. Audit
  includes `defaclnamespace=0` and requires the global function/type entry, since its absence
  means the built-in PUBLIC EXECUTE/USAGE still applies.
* Views: every dependency must be a plain `sbam` table equal to the declared bases; any
  foreign-schema relation or non-`pg_catalog` routine is refused.
* Routines/views need an owner-approved SHA-256 receipt of the exact definition (`routine_receipt`,
  `view_receipt`); a regex over source is no proof and no executable grant exists without it.
  Routine bases get the same barrier checks as view bases.
* Barrier policies are compared by command/roles/USING/WITH CHECK with the text the reused
  installer produces on a rolled-back probe schema, not by name. The default restrictive
  barrier may coexist with existing owner/project permissives. An exact positive identity
  entry is optional and accepted only without any other permissive policy; a changed identity
  predicate or identity beside another permissive refuses before privilege changes.
* `projects` carries a project gate; audit_log, notification_outbox and the three derivative
  caches are redaction-gated and need a named redaction contract.
* Effective schema CREATE (direct/PUBLIC/inherited) is revoked and audited for every role the
  plan touches, including exposure recipients, over `sbam` and `bam_guard`.
* A receipt pins only the exposure's own definition and owner. Provenance, transitive callee
  definitions/owners/ACLs, operators/types/casts, mutable callees and schema-replacement races
  remain an independent owner-reviewed protected gate; the digest does not prove them.
* The catalogue still needs independent owner review of read-field exposure per table.

## Remaining gates (not claimed)
Actor/private authorization (auth owner); sequence grants beyond revokes; view/routine
exposures do not exist yet and need per-table owner review; live apply/cutover; RLS barrier
rollout on live tables; synthetic qualification is not a deployment claim.

## Auth interface disposition (69a986)
* Reserved design IDs, not installed SQL contracts and not actor proof:
  `bam.auth.joined_customer_command.v1` (COMMAND) and `bam.auth.private_object_gateway.v1`
  (PRIVATE). A contract string is an owner-gated label; syntax never certifies a routine.
* The current reviewed routine grant list is EMPTY. The auth work is Python
  (`joined_commands.py`), not a PostgreSQL callable; no SQL schema/name/signature is approved.
  Do not invent signatures or grant raw tables for integration. Future grants need the exact
  routine owner/signature/source hash plus actor-verification and joined-transaction proof.
* `users`, `project_members`, `revoked_sessions`, `account_approvals` stay `security_authority`
  with no generic exposure; admin/member UI needs specific reviewed projections or commands.
  `account_approvals.session_id` is the IdP `sid`, and legacy `revoked_sessions.sid` is not
  issuer-qualified, so it must not be silently reinterpreted.

## Proposed auth authority set (not deployed)
`PROPOSED_AUTH_0085` classifies the 11 relations of the auth owner's revision
`0085_customer_session_authority` (a2459c50, down 0084) as `security_authority` with zero
generic exposure: customer_security_epochs, customer_session_{admissions,challenges,leases,
operations}, tenant_principal_bindings (tenant/actor columns where present; leases also
project), and global_principals, global_security_operations, global_session_families,
identity_issuers, principal_identities (global rows: no tenant locator, no fake NULL tenant).
They are NOT part of `CATALOG` (the 60 canonical-source model tables). `coverage_gaps` expects them only when
the tree actually discovers them, all-or-none (71 tables), so neither inventory is pretended
live. No barrier target, view or routine exists for them; the SQL routine grant list is empty.

The current local integration discovers all71 model tables. Its actual-PG qualification
uses the corrected installer directly (including explicit positive_entry), rather than
crediting the earlier stand-in as proof of this combined implementation. No real deployment
or current production policy state was queried.
