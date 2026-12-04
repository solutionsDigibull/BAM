# Central identity authority storage

Local implementation follows the approved final ADR76a07c91. Six central definitions in
`identity/central_models.py` extend the auth-owned storage contract without registering or
migrating them yet. Existing Users, roles, memberships, approval IdP sid and all stored IDs
remain unchanged. Keycloak still owns passwords, factors, refresh tokens and IdP sessions.

- `identity_issuers` retains exact issuer URI/config revision/client-policy reference and
  audited lifecycle. No browser-derived alias, email lookup or silent URI normalization.
- `global_principals` owns current global account state and its independent security epoch.
  Ordinary profile/login ORM row_version is never a grant/revocation epoch.
- `principal_identities` maps an immutable issuer/subject pair to one principal. Active or
  retired mappings need verified evidence and audit; no automatic account merge by email.
- `tenant_principal_bindings` connects the exact existing tenant/User composite parent to
  a principal. One-principal-per-tenant uniqueness awaits anomaly adjudication; it is not
  silently enforced on potentially ambiguous legacy data. Missing/ambiguous live bindings
  must deny rather than selecting a convenient first row.
- `global_session_families` records issuer-qualified IdP sid and its exact identity/principal
  FK. Family/principal and complete family/identity snapshots have exact unique parent keys
  for later tenant-admission links. A family tombstone is not a token or cookie store.
- `global_security_operations` records scoped disable/all-device/family commands, immutable
  intent fingerprint, preparation/terminal state, result fingerprint and deferred audit FK.
  Global versus family scope is explicit. A historical result is never fresh authorization.

The existing five customer session models remain tenant-scoped, not a complete global
registry. Next integration adds exact composite central references and captured principal/
family generations to tenant admission/lease state. Live global/tenant/project eligibility,
current grants and session timing must be read under the approved joined guard protocol.
A prior Coordinator ALLOW cannot authorize a later business transaction. No control RPC,
provider request, object transfer, SMTP or Temporal call occurs under authority SQL locks.

## Enforcement and integration requirements

These declarations constrain relation shape, scope, positive revisions, bounded indexed
external strings, state pairs, audited terminal results and retained references. They do
not prove immutable identity, monotonic security epochs, non-reopenable tombstones, audit
content/platform ownership or safe privileged procedures. The coordinated migration must
add those database protections and narrow actual authenticated role grants. A generic
runtime role must have no direct authority table DML or private/global scans.

The deferred audit FK allows a terminal projection and its mandatory audit append in the
same transaction; a missing audit reference fails commit. It does not prove the audit's
semantic action/actor/target matches the command. The owning guarded command must check
that exact relation and make denial/state/audit/outbox atomic before returning success.
No automatic purge, hard-delete permission or source identity reassignment is introduced.

No migration number is allocated by this document. The DB implementation owner coordinates
protected login mapping/RLS/pools and current Alembic head; auth owns these central/session
models and joined authority semantics. Do not import the unapproved accounting0084–0087
stack merely to obtain0088. Preserve bdf expense/fc principal-connection checkpoints and
original1411dirty files. Fresh upstream is merged locally before the integration slice;
no protected branch, canonical or fork push is authorized by architecture approval.

SQLite tests verify relational shape and deferred FK failure only. Actual PostgreSQL
role/RLS/trigger/immutability, concurrent revoke/command, postwait clock, savepoint/flush,
unknown commit, real Keycloak/Next.js and complete hosted recovery remain required. These
models are not discovered, installed or used by routes; no production readiness is claimed.
