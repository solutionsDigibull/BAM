# SQL read admission: disabled integration contract

This candidate is for ordinary protected reads. It does not authorize business mutations,
perform authentication ceremonies, enroll unknown sessions, extend activity, commit a
transaction, install SQL functions or grant runtime EXECUTE. A preliminary ALLOW is not
a capability for another transaction. No HTTP cutover is enabled by importing it.

## HTTP owner input

The HTTP owner supplies a cryptographically verified `CurrentUser`, its exact signed
issuer/subject/sid/client and token expiry, and the server-owned app-lease UUID from the
BFF session (not a URL/header/body UUID, not the IdP sid). Resolve the selected BAM actor
User.id and tenant from the verified workspace context. Supply the retained central
issuer/principal/family IDs and captured principal/family versions, current binding/grant
revision, the externally issued recovery permit, server-issued operation/audit UUIDs and
retention horizon. Construct the existing `Request` with EVALUATE/BACKGROUND only.
An unknown lease denies; it never falls back to enrollment or transitional user_sessions.
Proof ingress remains the HTTP owner's responsibility. Passing a constructed CurrentUser
or an arbitrary `assert_verified_ingress` callback is not cryptographic verification.

Open one COMMAND-purpose Session/root using the trusted pool binding. Run
`acquire_credential_receipt(session, binding)` before other authority locks, then pass
`credential_receipt.current_receipt` into `SqlReadAdmissionStage` as `credential_receipt`.
The callback is a local held-root assertion, not a broker or a new verification RPC.
`SqlReadAdmissionStage` takes these keyword-only arguments:

- request, user, capture, permit, tenant_binding_revision, required_role;
- source_until (verified token expiry), audit_id, retain_until;
- credential_receipt(session, context), assert_verified_ingress(user, binding, expiry), clock.

The stage executes `bam_auth.admit_session_v1` and checks the returned backend PID/xid8
against the credential receipt on the exact Session, Connection and physical driver.
Only `outcome == 'allow'` permits reads. Call `assert_read_held(session, context)` before
and after protected reads and immediately before the owning commit. It checks the root,
physical handle, PostgreSQL transaction ID, permit/credential/source/session deadlines
and monotonic observed clock. Commit/rollback, reconnect, raw COMMIT/BEGIN, replacing the
Connection transaction, wrong context or cleanup uncertainty invalidate the stage.
Any wrapper failure poisons the Session for further stages; rollback/discard it. Preserve
cancellation. `close()` invalidates the handle but does not release sockets or locks.

The stage deliberately does not own response publication or the final commit. The owning
request adapter must keep reads and checks on the same root, commit the security journal
and tightened caps/terminal denial, and withhold the response on unknown commit or late
expiry. A bare `.outcome` property is not a held-root assertion. Never use it after commit
or for a mutating handler. A separate joined SQL-backed command boundary remains needed;
the existing Python joined coordinator does not grant the restricted LOGIN raw authority
DML. There is no generic SQL callback/definer escape hatch in this candidate.

## SQL scope, lock order and trust

`bam_auth.admit_session_v1` has a fixed signature and fixed search_path, qualified tables,
PUBLIC EXECUTE revoked and no caller grants. It calls the credential-first R0 identity
entry, then Tenant SHARE, optional Project SHARE, User UPDATE (strong mode upfront for
same-actor journal arbitration), exact principal binding SHARE, grant epoch SHARE,
applicable project membership SHARE, admission SHARE and lease UPDATE. It never acquires
finance R1 after tenant locks: do not use it as a prelude to financial admission.
All membership/binding/epoch writers must participate in the approved principal/tenant/
project/user ordering; counting a binding does not serialize arbitrary rogue inserts.
Current duplicate principal-to-tenant-user candidates fail closed. This candidate retains
the legacy exact User.keycloak_sub==subject check; alias/multi-tenant schema integration
requires explicit review against the new workspace model, not silently picking a row.

The signed roles intersect current SQL portal roles. Admin reads require known assurance
level2 from the trusted verified ingress; fresh auth_time alone is not MFA. FDE reads
require level1. Missing realm ACR support remains a fail-closed deployment requirement.
No caller can set a role array/assurance integer and obtain authority unless it already
has the narrowly reviewed authentication-component EXECUTE privilege. Generic tenant
COMMAND/READ/JOB/PRIVATE logins receive none. Function ownership/column grants alone do
not prove RLS passage: production owner policies and command exposure still need actual
role/RLS tests and allowlist review, without BYPASSRLS or raw caller-table grants.

It compares current authority and immutable enrollment captures, persists only stricter
caps, increments the observed revision, and journals audit/outcome on the same root.
`last_interactive_at`, `initial_auth_at`, auth generation and step-up time are never touched.
Idle/absolute expiry or mismatched enrollment binding is a retained denial. Unknown leases
are journaled without enrollment. Exact operation replay is `replay`, never fresh ALLOW;
changed fingerprints fail closed. Operation IDs are internal server UUIDs. Results carry
PID/xid but no independently reusable token. Post-wait and final clocks must be current.

## Evidence and outstanding gates

The owned PostgreSQL fixture uses actual central models/triggers and actual app-session
model constraints, with minimal synthetic tenant/project/user parents and a synthetic
trusted ingress/credential-receipt callback. It is not the canonical whole migration,
real Keycloak verification, actual pooled receipt implementation, production RLS owner
exposure, all-writer closure or HTTP acceptance. Do not credit these tests as cutover.
The physical-root escape case intentionally triggers SQLAlchemy's warning about a root
being deassociated during its cleanup; the escape is refused. Failed fixture evidence
and intermediate run logs are preserved separately; the first replay failed on a varchar
vs text return mismatch, corrected with an explicit text cast. Full make check not run.

Current exact qualification:25 PostgreSQL cases pass (2.07s, zero failures/errors/skips;
one expected physical-root cleanup warning). This includes live project-assignment
absence, duplicate principal binding, disabled actor, assurance refusal, cumulative cap
tightening across role removal, rollback atomicity and nine root/deadline/cancellation
escape cases. Ruff, Black and strict mypy pass for the three new Python files. The own
fixture3bbeaa7b40731474b0a5fb76fbb0dff09c844b67cb374cab40416f2198697a4e,
its private socket and child process were removed; peer Keycloak/PostgreSQL were untouched.
