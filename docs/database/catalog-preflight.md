# Read-only database catalog preflight

`tenancy.catalog_repository.collect_catalog(connection)` performs D01's authorized local
metadata contract. It acquires no connection, reads no environment/credential file and is
not registered as an API. A live caller still needs separate explicit live catalog access
approval. Supply a fresh approved maintenance connection, never a guarded tenant pool.

The collector owns a repeatable-read READ ONLY transaction and bounds lock/statement waits.
It refuses a caller's active transaction, exports a complete result or raises, and never
commits/rolls back caller work. It enumerates non-system persistent schemas, relations,
columns, RLS policies, constraints, indexes, routine security/ownership/default ACL metadata,
LOGIN flags, memberships and database discovery scopes on the connected database. A database
name/CONNECT flag is NOT proof its catalog, data or backups have been inspected. Run each
separately authorized database scope explicitly; there is no automated privileged traversal.

Do not mistake this snapshot for an ACL solver, all-writer proof or tenant access test.
Missing RLS, FORCE=false, policy roles, owner/BYPASSRLS/default grants and helper/view flags
must be reconciled with actual restricted-role probes and source contracts. Views, shared
PUBLIC/default permissions, indirect memberships and operator privileges remain distinct
paths; roles' NULL explicit ACL is not equivalent to denial. PostgreSQL's default privileges
must be considered, not only printed ACL entries. Source/runtime/schema revision alignment
and vendor service ownership still require the runtime operator's evidence.

Customer rows, password catalogs, raw routine bodies, raw constraint/index/policy definitions
and arbitrary role/function setting values are not exported. Server-side SHA256 fingerprints
allow an authorized owner to compare definitions without copying an accidentally embedded
credential into a report. Only search_path values and setting names are exported. Fingerprints
are integrity references, not verification of source safety or signed evidence. The report
contains database/role/object names and remains restricted operational metadata.

The immutable JSON report records server version, database, authenticated and execution role,
read-only/isolation state, snapshot and server observation time. Its SHA256 is not architecture,
implementation, financial or production approval. PostgreSQL16 is the tested catalog version.
A failed query is a failure requiring the whole error and scope to be retained, not an empty
inventory or permission to retry under somebody else's credentials. No live SQL is run by
this document or importing the module.

Password-validity metadata is exported as PostgreSQL text, preserving `infinity` without
Python datetime overflow. It is not interpreted as the mapping expiry, app session lifetime
or proof that an existing backend was disconnected.

Publication path inventory also includes internal and application trigger flags/routine IDs,
server-side view/trigger definition fingerprints, rewrite dependency IDs, inheritance edges
and extension names/versions/owners. It exports no trigger body or trigger arguments.
This identifies implicit writers/FK-trigger paths for later review; it does not execute or
certify them, infer a complete runtime call graph or inspect external extension configuration.
