# Principal epoch and family-registration SQL candidates

These definitions allocate no migration, install no function and grant no runtime
caller EXECUTE. They supplement the existing credential, identity and family-revoke
entries. HTTP, BFF, broker, Keycloak and operator/recovery authorization remain
separately owned integration. No current production acceptance follows from this file.

## Principal epoch transition

`bam_auth.revoke_principal_v1` accepts only REVOKE_ALL and DISABLE_PRINCIPAL for the
principal of the exact verified issuer/subject/session-family supplied by the trusted
authentication component. It is a verified-self command, not an administrator's
cross-principal targeting API. A tenant database login or tenant ADMIN role is not
global operator authorization. The exact component/purpose and action allowlist require
independent review before any EXECUTE grant; callers must not forward raw HTTP actor
UUIDs or an unverified `disable=true` request as authority.

C0 precedes issuer SHARE, principal UPDATE, identity SHARE and exact family SHARE.
Mutation strength is selected at entry. The principal UPDATE serializes all epoch
writers and journals. The routine writes a platform audit, increments the principal
security epoch and row revision exactly once, and records its immutable global security
operation on the same root. DISABLE_PRINCIPAL also makes account_state DISABLED;
REVOKE_ALL retains ACTIVE. No family, app lease or sibling user row is rewritten.
Every subsequent guard must compare its captured principal epoch with the locked current
epoch; this is what invalidates old sessions across tenants. A stale cached ALLOW never
suffices for later business work.

Exact operation retries may return REPLAY at the resulting epoch/state without another
increment. A changed identity, action, intent, audit or operation ID is refused. A later
independent transition can make recovery fail closed; authorized receipt recovery is
still a separate port. Terminal disable is not reopened here. Principal/identity
creation, privileged cross-principal disable, factor-reset proof, operator channel and
break-glass authorization are not implemented by this verified-self routine. Tenant-only
user/grant changes must use their tenant authority epochs and reviewed writer protocol;
they must not silently disable a person's unrelated tenant memberships globally.

## Family registration

`bam_auth.register_family_v1` registers a new issuer-qualified sid for an already ACTIVE,
verified principal/identity. It never merges accounts, resolves by email, activates a
pending identity, chooses a tenant from a browser UUID or creates a tenant User binding.
Initial account approval and principal/identity provisioning remain a distinct trusted
command boundary. No implicit adoption of historical records is allowed.

The trusted ingress must cryptographically verify the active ceremony: issuer, audience
and azp, signature/current key policy, nonce/PKCE/state, signed auth_time/expiry and
required assurance/roles. The SQL digest is a retained binding fingerprint, not proof of
any of those facts. The verifier must bind it to this exact principal, issuer, subject,
sid and current issuer config/client-policy revision. An arbitrary hash or constructor
is not verification. Ordinary unknown-session requests must still deny; they may never
invoke this registration automatically.

C0, issuer SHARE, principal UPDATE and identity SHARE are held before family insertion.
Existing families are checked under SHARE after that principal guard. It requires a
bounded fresh ceremony, finite proof/permit times, exact issuer config/policy and the
current principal epoch. It stages an audit and immutable family identity together.
The proof binding and original auth timestamp are retained in nonsecret audit metadata.
It does not store JWTs, OTPs, passwords or nonce plaintext. An exact retry is REPLAY;
a different family UUID for an existing issuer/sid, altered proof or revoked family is
refused. Full enrollment must consume the one-use challenge and create the app admission
and lease on the SAME root before a commit response; family registration alone grants
no browser session or business authorization.

## Root ownership and failure

All entries require the caller's active-root credential receipt, external recovery permit
and reviewed human ingress. STAGED is not a commit acknowledgement. Keep the exact
Session, physical Connection and root until the commit owner completes; commit, rollback,
reconnect, root replacement or cleanup uncertainty invalidates any staged result.
No provider RPC or credential fetch occurs while SQL authority locks are held. Calling
these mutation entries after a read-only R0 guard is prohibited; no lock upgrade shortcut.

Clock/permit checks run after waits and after writes. Constraint collisions/overflow use
a fixed 28000 diagnostic, with no payload echo. Cancellation and operational errors are
not swallowed. This does not prove a strict wall-clock bound on the caller's eventual
COMMIT. Unknown commit recovery cannot become another dispatch or a fresh ALLOW.

The isolated tests use actual central models and transition trigger definitions with
synthetic tenant/user parents and a real audit table. They do not cover whole-schema
migration, every production ACL, complete writer closure or actual human/IdP journeys.

## Current qualification

The two entries pass28 actual PostgreSQL cases (1.99s, no failures, errors or skips)
on the current source:12 principal cases and16 registration cases. This includes two
actual COMMAND credentials mapped to different tenant IDs observing the same global
principal epoch: revoke-all through the first invalidates the second's original capture.
Reader/writer and registration/revocation barriers are exercised in both directions.
Rollback, replay, action/scope/policy mismatches, stale proofs, sid collisions and generic
LOGIN EXECUTE/raw-DML denial are included. This is scoped R0 proof, not customer grant or
all-writer acceptance. Ruff, Black, strict mypy and the staged secret scan pass.

The fixture used its own cached PostgreSQL16.15 container at384MiB RAM=swap,1CPU and
network none, with the unchanged3072MiB three-sample host guard and20-minute ceiling.
The independently identified existing Claude PostgreSQL container was not accessed or
changed. Only the new fixture's socket, database, container and owned temporary data
were used and removed. Full `make check`, hosted tests and real proof verification were
not run. The current integration's newer full server run is a separate result.
