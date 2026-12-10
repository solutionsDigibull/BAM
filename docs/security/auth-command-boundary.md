# Trusted authentication SQL boundary - local implementation checkpoint

The selected architecture remains unchanged: tenant-specific fixed authenticated LOGINs,
trusted human-verification command component, co-located authority and one joined root.
This checkpoint implements the exact credential assertion body only. It does not implement
human enrollment, global registration/revocation or the business-command SQL routines.
No role, function, schema, caller grant or migration is installed by importing the module.

## Role and privilege boundary

`bam_auth_owner` is a separately reviewed limited NOLOGIN routine owner, not the global
maintenance identity or a reused `bam_guard_owner`. It must have no LOGIN, superuser,
BYPASSRLS, role creation, role membership or unrelated ownership. A future maintenance
installer must refuse preexisting unreviewed objects/default ACLs and create functions,
change ownership and revoke PUBLIC EXECUTE in the SAME transaction. No runtime app startup
installs this recipe. The emitted DDL contains no raw `sbam` grant and no caller grant.

The approved trusted auth-component caller is a tenant-specific COMMAND-purpose LOGIN
whose credential delivery is restricted to the trusted auth component. Generic tenant
COMMAND services do not inherit EXECUTE just because their registry purpose is command.
READ and JOB identities receive no auth-function EXECUTE. PRIVATE receives exactly three (see
"PRIVATE purpose amendment" below). A new universal multi-tenant
"authority" principal is not introduced. A compromised trusted auth component can
impersonate served actors within its tenant authority; this residual trust is explicit.

The credential-only function owner needs USAGE on `bam_guard`, exact EXECUTE on
`bam_guard.tenant_binding()` and SELECT of just
`principal_bindings(role_oid,created_at,valid_until,state)`. The existing protected helper
owns the registry SHARE lock; no broad registry UPDATE grant is needed by this wrapper.
Adding human routines later requires per-function least-privilege review, not granting
all global table privileges to this first function owner.

## Exact C0 function and pooled port

Implemented signature:

```sql
bam_auth.assert_credential_v1(
  p_tenant uuid, p_generation bigint, p_login text, p_role_oid oid, p_database text
)
RETURNS TABLE (
  role_oid oid, login text, database_name text, tenant_id uuid,
  credential_generation bigint, purpose text, backend_pid integer,
  transaction_id xid8, checked_at timestamptz, binding_valid_until timestamptz
)
```

The frozen body is `CREDENTIAL_SQL` in `db/auth_command_sql.py`. It calls the existing
VOLATILE protected helper first; that helper holds the actual authenticated registry
mapping FOR SHARE, re-reads role flags/ownership after waiting, and refuses retired or
expired bindings. The wrapper then matches exact session_user role OID/name, current
database, tenant, credential generation and COMMAND purpose. It rechecks finite mapping
lifetime using server clock AFTER guard waits and transaction-ID assignment, and returns
backend/current transaction identity. It has no actor arguments, no GUC authority, no
SQL string evaluation and no business ALLOW result. Exceptions have a fixed diagnostic.

The pool must call this BEFORE R0 on each new root. Preserve a private internal receipt
bound to exact Session, SQLAlchemy Connection, root transaction, backend PID, xid,
authenticated binding and returned expiry. `assert_credential_held(session, context)`
then checks that held receipt locally: the same root/connection remains active, tenant
and binding match, no scope refusal or clock regression, and the lifetime is current.
It must refuse on root end, reconnect, retirement, scope switch or proof absence; rebuild
by verifying at the next root before R0. Session.info alone and a stale receipt from an
older checkout are not proof. No provider/credential RPC or new C0 acquisition occurs
while R0-R9 are held. Warm pool sockets still verify their current mapping per root.

The caller owns transaction rollback/cleanup and any terminal capacity uncertainty.
This function does not prove actual server termination, independent recovery custody or
the provenance of a browser identity. The outside-SQL RecoveryPermit is still mandatory.

## Frozen & implemented routine surface (verified against real PostgreSQL)

Ownership of this scope was transferred (CHECKPOINT-20261208, order step 1). The following
families are now frozen and implemented as `SECURITY DEFINER` routines with fixed
`search_path=pg_catalog,pg_temp`, PUBLIC revoked, EXECUTE granted to one restricted LOGIN per
purpose. Proven by `tests/unit/test_central_authority_postgres.py` (16 pass, real restricted
LOGIN identities + two-connection concurrency; route-level fencing not relied on).

Write core (`db/auth_write_sql.py`, owner `bam_auth`):
- `bam_auth.admit_session_v1(cmd, issuer, subject, user_agent, tenant)` -> `(outcome, reason, expires_at, idle_expires_at)` — verified-token first-sight principal registration (initial `principal_security_epoch=1`), session-family registration bound to the current epoch, admission/lease evaluation. Re-sign-in binds a NEW family to the CURRENT epoch and does NOT advance it.
- principal-wide revoke / revoke-all / hold — each advances `principal_security_epoch` by exactly one, writing the matching security audit row in the same ordered root.

Operator & reset authority (`db/platform_authority_sql.py`, owner `bam_platform`):
- `bam_platform.operator_principal_v1`, `operator_grant_v1`, `operator_revoke_grant_v1`.
- `bam_platform.operator_disable_principal_v1(target, actor, key, reason)` -> `bigint` new epoch. Two-person rule (actor must be a distinct ACTIVE operator); idempotent by `request_key`.
- `bam_platform.operator_reset_credentials_v1(target, actor, factor PASSWORD|MFA|BOTH, key, reason)` -> `bigint` new epoch. Break-glass: an operator's own credentials only by a DIFFERENT operator; idempotent by `reset:<key>`.

**Authentication-invalidation horizon (ADR 0054; direction fixed, independent review required):**
`global_principals.auth_valid_after` is the authoritative horizon. `revoke_all_v1`,
`operator_reset_credentials_v1` and `operator_disable_principal_v1` advance it monotonically
(`greatest(auth_valid_after, clock_timestamp())`) in the same root that bumps the epoch.
`admit_session_v1` / `operator_admit_v1` refuse a NEWLY registered family whose issuer-verified
`auth_time < auth_valid_after` (`stale_authentication`), closing the new-sid gap epochs do not cover.
Ties go to the invalidation (second-precision `auth_time` vs sub-second horizon); future `auth_time`
(>30s) refused; `auth_time` trusted only from verified proof; horizon monotonic (guard_auth_horizon).

**Frozen epoch semantic (flagged for the mandatory independent security review, NOT self-approved):**
revoke / MFA-reset / disable are each exactly ONE epoch-advancing writer. `BOTH` reset is a
single advance. A single advance invalidates every session bound to the prior epoch; disable
additionally sets `account_state='DISABLED'`, which independently blocks new admits, so no
second advance is required or performed. Example trace (test CA-OP02): register=1, reset BOTH=2,
disable=3. This resolves the previously-red operator-disable test; the correction was to the
test's off-by-one expectation, consistent with the audit-row count (2 resets + 1 disable = 3).

## Remaining routine surface - NOT yet implemented or granted

Freeze exact typed SQL signatures, result shapes, journal semantics and actual-role tests
before adding the remaining family:

4. Joined business command entry and publication, keeping C0/R0-R9 guards and business,
   audit, journal and outbox in one root. A protected SQL transaction context may be
   required; arbitrary GUC/UUID/detached ALLOW is insufficient.

A Python ORM call cannot run under elevated function privileges merely because another
function was called earlier. Existing Python guards/stagers remain executable fixture
references and adapter contracts; HTTP wiring must use actual reviewed SQL-backed ports
before the raw table grants are denied in production. Do not grant the caller raw global
SELECT or critical DML as a bridge. No temporary dual-authority deployment is accepted.

## Verification and next acceptance

Eighteen static/source-surface tests pass for this checkpoint: exact signature, fixed
security-definer path, post-wait scope/time checks, PUBLIC revocation and absence of
caller/raw-critical grants or automatic installation. These are NOT PostgreSQL execution,
ACL, mapping-wait or role-isolation proof. A separate owned PostgreSQL fixture must prove
allowed trusted caller and denied generic callers; wrong tenant/login/OID/database/
generation/purpose; expiry/retirement waits; safe function ownership/default ACLs/temp
shadowing; and exact receipt invalidation across root/reconnect. No migration revision
is allocated here. Real installer/grants and C0 pool wiring remain disabled pending review.

PostgreSQL's [security-definer guidance](https://www.postgresql.org/docs/16/sql-createfunction.html)
requires a trusted search path, temporary schema last and selective EXECUTE privileges.
The [locking reference](https://www.postgresql.org/docs/16/explicit-locking.html) describes
transaction-held row locks. Those platform properties do not establish our complete
all-writer, expiry, credential-delivery or production acceptance by themselves.

## Actual C0 SQL qualification

The exact2b5b9df4 SQL body now passes11 owned PostgreSQL16.15 cases (2.98s, zero
fail/error/skip). The trusted COMMAND LOGIN receives its exact OID/name/database/tenant/
generation/purpose/backend/current-xid receipt; generic COMMAND and READ identities
cannot EXECUTE. Wrong tenant, generation, LOGIN, OID or database refuses with the fixed
28000 diagnostic. Giving EXECUTE alone to a READ-purpose identity still refuses through
the protected mapping check. PUBLIC EXECUTE is absent, and the caller cannot SELECT the
raw registry. A real competing registry UPDATE lock then rollback outlasting the binding
lifetime proves post-wait expiry refusal, rather than checking only an injected clock.

Fixture-only maintenance explicitly created isolated roles/schema and allowlisted the
synthetic callers. No automatic installer or caller-grant policy is accepted by that
setup. Unsafe preexisting-owner/default-ACL reconciliation, temporary shadowing, pool
receipt lifecycle and actual human/command authorization remain separate acceptance.

Exact source hashes, JUnit results and resource/cleanup records are retained at
`/home/Fool/bam-hosting-lab/auth-credential-pg-20261205-084152/`. The isolated fixture used
384MiB RAM=swap,1CPU,networknone, own private socket and tmpfs data under the unchanged
3072MiB three-sample guard. Its exact container was removed and the test child reaped.
No shared test socket, real credentials, live DDL, remote write or production grant was
used. This is C0 proof, not proof of the remaining SQL authority boundary or HTTP cutover.


The follow-up committed-retirement race is now included in the same12-case C0 suite
(3.27s, zero failures/errors/skips). A real `retire_principal` transaction holds the
mapping UPDATE lock, the wrapper is observed waiting via `pg_stat_activity`, and after
retirement commits the wrapper raises the same fixed28000 diagnostic. The retained
RETIRED mapping and exact retirement operation ID are verified. This complements the
expiry-after-rollback test without changing the SQL body. Current evidence replaces the
11-case count, rather than being added to it. Final run:
`/home/Fool/bam-hosting-lab/auth-credential-pg-20261205-084519/`; exact owned container absent
and test child reaped. Pooled root-receipt validation remains the pool owner's next step.

## Credential-first R0 SQL guard

`db/auth_identity_sql.py` emits `bam_auth.lock_identity_v1` with exact typed credential,
issuer/principal/family, external issuer/subject/sid, expected epoch/generation and
external permit-expiry arguments. It executes C0 first, then locks issuer, principal,
identity binding and family FOR SHARE in the approved order. Each row is read under its
lock and matched to current ACTIVE identity and exact captured values. Wall clock is
checked after all waits against credential and permit expiry. The return is scoped
capture/backend/transaction identity and a deadline, never a business ALLOW.

This is a fresh-root entry BEFORE R0/R2-R9. Do not call it to reacquire C0 below domain
locks. Permit expiry is trusted-component input, not proof of independent recovery custody;
the existing external provider assertion is still required. Neither this entry nor the
C0 wrapper grants human authority to arbitrary UUID arguments. Only an independently
allowlisted trusted auth command component may eventually invoke it; no caller EXECUTE
is emitted. A generic COMMAND credential remains insufficient.

The limited NOLOGIN owner needs SELECT and column UPDATE(row_version) on the four global
relations because PostgreSQL locking SELECT requires UPDATE permission. Those privileges
belong to the function owner only, never authenticated callers; existing transition
triggers remain mandatory. The function does not mutate rows or install anything.
Registration, revocation, tenant/grant/admission SQL routines and the joined business
command boundary remain unfinished. Python adapters cannot inherit definer privilege
after the function returns; do not add raw caller grants to bridge that gap.

Qualification:14 static/source tests and six actual PostgreSQL guard cases pass, with the
existing12 C0 cases in one18-case run (3.06s, zero skip/error/failure). The R0 fixture uses
minimal synthetic global table parents, not canonical migrations/triggers or production
ACLs; it proves exact-lineage success and wrong principal/family/subject/epoch/expired
permit refusal. Actual global-revoke wait barriers and per-function owner/ACL census
remain acceptance requirements. The first harness run skipped six new cases after a
fixture import was removed; it is preserved as NOT_PASSED, not credited. Corrected run:
`/home/Fool/bam-hosting-lab/auth-identity-sql-pg-20261205-151251/`. Both owned fixtures were
removed with child cleanup verified, using unchanged384MiB equal memory/swap,1CPU,
networknone and3072MiB three-sample pressure guard. No live or remote changes occurred.

R0 follow-up qualification now passes22 actual C0/R0 PostgreSQL cases (3.19s, zero
fail/error/skip), replacing the18-case count above. Four new cases add mismatched family
sid, permit expiry more than60seconds ahead, and both actual epoch-writer orderings:
a completed R0 SHARE guard blocks a concurrent epoch UPDATE until its transaction commits;
a prior epoch UPDATE blocks the guard, then after committing makes its stale epoch input
fail with fixed28000. Wait state is observed via `pg_stat_activity`, not inferred from
elapsed time. The original SQL body is unchanged. Synthetic parent-schema limits and
missing canonical trigger/installer/role/human-command acceptance still apply.
Final evidence: `/home/Fool/bam-hosting-lab/auth-identity-sql-pg-20261205-154101/`.
Owned fixture absent and child reaped; no live infrastructure or remote changes.

## Exact-family revocation candidate

`db/auth_revocation_sql.py` emits `bam_auth.revoke_family_v1` only. It installs
nothing, allocates no migration, grants no caller EXECUTE, and is not wired to HTTP.
Only a separately reviewed trusted authentication component may eventually invoke it
with an exact verified issuer/subject/sid family and server-issued operation/audit IDs.
The credential guard proves the configured database caller, not the human. Generic
COMMAND, READ and JOB credentials must not receive this privilege. This is not an
administrator disable-account or global revoke-all API.

The entry acquires C0, issuer SHARE, principal UPDATE, identity SHARE and family UPDATE
in that order. Principal UPDATE serializes journal identities for the same principal.
Do not call it after an ordinary SHARE-only identity guard: the mutation modes must be
selected at entry, without upgrades. It validates current identity, captured epoch,
family generation and permit after waits. Audit, family tombstone/generation advance
and immutable operation receipt are staged on the same root. The caller owns commit;
`STAGED` is not an acknowledgement or permission to perform a business effect.

An exact retry returns `REPLAY` without extending session activity, reopening a family
or writing another audit. A changed intent, request collision, stale generation,
wrong identity or expired permit fails closed. Retention is never reduced. The trusted
caller must supply a reviewed retention horizon covering every issued app lease,
recovery/replay window and legal hold; the family/operation retain the larger existing
horizon. No purge permission is provided. Other global or tenant revocations may make
an unknown-commit retry fail closed; a separate authorized receipt-recovery reader is
still required and must not turn a receipt into a fresh ALLOW.

The routine rechecks permit/credential time after its mutations; an error removes all
its effects. This does not bound the caller's later COMMIT statement. The commit owner,
external recovery permit issuer, verified human-proof ingress, deadline enforcement and
HTTP logout/Keycloak behavior remain integration requirements. Low-level SQL errors for
identifier collisions, constraint failures and overflows are replaced with a fixed
28000 diagnostic. Cancellation and operational errors are not swallowed.

The restricted-LOGIN fixture uses the actual six central model definitions and their
transition triggers, with synthetic tenant/user parents and a real audit table. It
checks atomic audit/journal/tombstone, rollback, exact replay across timezone changes,
changed intents, generic-caller denial, guard/revoke ordering and expiry after waits
and during mutation. It is not a canonical whole-schema migration, hosted Keycloak or
production allowlist acceptance test.

Qualification for this candidate:17 actual PostgreSQL cases pass (1.95s, zero skips,
failures or errors);32 existing C0/R0 static contract checks also pass (0.29s), as do
Ruff, Black and strict mypy for the two new Python files. The first attempt retained
one passing case and11 setup errors caused by a reused unique issuer URI; the fixture
now uses an independent issuer URI for each retained lineage. The final owned fixture
was removed after execution. Full `make check` and real IdP/HTTP acceptance were not run.

The caller must retain its verified credential receipt on the exact Session, physical
Connection and active root for the entire call/result consumption. The returned
`STAGED` value has no independent backend/xid capability and becomes unusable after
commit, rollback, reconnect or root replacement; only the commit owner's acknowledged
result may drive a logout response. Family revocation changes only that family's state
and generation. It does not change `principal_security_epoch`; principal-wide revoke,
MFA reset and account disable require their own reviewed epoch-advancing writer.

The follow-up PostgreSQL run passes18 cases (2.23s). The added case catches the fixed
constraint diagnostic inside a caller savepoint, rolls back that savepoint while
keeping the outer root open, and independently acquires principal/family UPDATE NOWAIT
locks. No operation receipt or family mutation survives; the root remains usable.
The emitted SQL is byte-identical to the17-case candidate. This is not permission to
continue business work after an authentication failure; production callers must abort
or follow the separately reviewed recovery contract.

## PRIVATE purpose amendment (owner-approved boundary change; independent review still required)

**Problem.** The private actor stores (assistant threads, connections) are PRIVATE_ACTOR relations:
only a PRIVATE-purpose principal may touch them, never COMMAND. Under the previous rule ("READ/JOB/PRIVATE
get no auth-function EXECUTE") a private write could not hold the caller's current session authority
(R0/R1) to COMMIT, so it could commit after a concurrent logout-all. A non-atomic COMMAND-side fence
would not close that gap.

**Decision (narrowest atomic model).** The PRIVATE root runs the SAME joined-command transaction as
COMMAND (`run_joined(..., purpose=PRIVATE)`; `JoinedCommandRuntime.open(..., purpose)`), and the PRIVATE
runtime group receives exactly:

- `bam_auth.assert_private_credential_v1(uuid,bigint,text,oid,text)` - the C0 proof, the identical body
  to `assert_credential_v1` bound to `'private'` (the COMMAND routine stays frozen to `'command'`; each
  purpose can prove only its own binding, READ/JOB neither);
- `bam_auth.admission_capture_v1(text,text,text,uuid)` and `bam_auth.apply_lease_mutation_v1(...)`;
- the same own-tenant authority-table interface COMMAND has (RLS scope policy `bam_joined_private_scope`,
  SELECT, and the single lock column `updated_at`; NO DML) plus that lock column on `tenants`, `users`,
  `projects`, `project_members` (a row lock needs a column UPDATE privilege) and SELECT on `tenants`.

It does NOT receive any admit / revoke / hold / operator routine, the COMMAND C0, or any DML on the
authority tables. COMMAND and READ still cannot reach the private stores. The residual trust is the same
as COMMAND's (the PRIVATE login can mutate leases of its own tenant through the reviewed routine); the
private COMMAND-side data isolation is unchanged because COMMAND never touches the private stores.

**Why not the alternatives.** (A-wide) granting PRIVATE all `bam_auth` routines: rejected, it would let a
private-store login admit/revoke sessions. (B) COMMAND-side routines writing the private tables:
rejected, it would put private actor data in the COMMAND blast radius and need per-table definer
routines that cannot verify the actor without a proof of the same transaction. (C) a non-atomic fence:
rejected by owner decision (atomic enforcement preferred).

**Installation.** `tenancy/provisioning.py::install_private_authority` (maintenance, after
`install_central_authority`, `install_credential_c0`, `install_admission_capture` and the COMMAND
`install_joined_command_interface`). `install_joined_command_interface` now takes a purpose and its
"keep" policies exclude every runtime group, so installing PRIVATE never widens COMMAND.

**Proof.** `tests/api/test_private_joined_postgres.py` (real restricted PRIVATE/COMMAND/READ logins, two
connections): the privilege matrix is exactly as above (p01); COMMAND/READ cannot read the private store
(p02); default-off vs joined atomic put, replay, 428/412 (p03); a stranger or unassigned FDE never reaches
or sees another user's thread (p04); first-save race loser is a precise 412 (p05); revocation-first (p06);
command-first - the revoker WAITS in pg_locks and the private write commits first (p07).

