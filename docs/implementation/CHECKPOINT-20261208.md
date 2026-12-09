# Checkpoint 2026-12-08: what is done, what is not, and how to continue

> **UPDATE 2026-12-08 (ownership taken, branch `claude/central-authority-impl`).** The "NOT STARTED"
> rows below for the central authority SQL write core, operator/reset authority, epoch semantics and
> interim-session retirement are **superseded** — those are now implemented and verified on the owned
> PostgreSQL fixture (restricted LOGINs + two-connection races). See register **IMPL-CA**.
> Verified this pass: contract frozen incl. epoch semantics (obj #1); write core + operator/reset
> authority green — `test_central_authority_postgres.py` 16 pass (obj #3/#5); interim `user_sessions`
> /`SessionEnforcer` retired, cutover migration `0104` (obj #8), session/auth batch 456 pass;
> platform-operator sessions enforced and the strict xfail resolved — fence suite 77 pass (obj #10).
> Config3 WIP preserved at `1f4fdde4`. Milestones: `4fcaf725`, `1aaa2622`, `ce2d6c03`. Head `0104`.
>
> **UPDATE 2026-12-09 (routing-ON runtime + C0 bootstrap).** Objective #1 DONE and objective #2 C0 core
> done, both verified LIVE + gate green (539 sel / 538 pass / 0 fail, exit 0). Head now `0105`.
> - `scripts/e2e/routing_stack.sh {up|token USER|down}` builds the owned routing-ON stack: real Keycloak
>   26.8, PostgreSQL 16 (TCP+scram), `provision_routing.py` (central authority + RLS + per-tenant
>   READ/COMMAND/PRIVATE restricted LOGINs + registered issuer + routing.json), API `DB_ROUTING=on`
>   `SESSION_ENFORCEMENT=on`. `kc_authcode.py` = scripted auth-code+PKCE login -> token with auth_time.
>   VERIFIED LIVE: GET /me 200 (first-sight central registration via routed COMMAND login), POST
>   /admin/projects 201, logout-all 204 then reuse 401 admission_revoked, cross-tenant GET 404.
> - `provisioning.install_credential_c0` installs `assert_credential_v1` (EXECUTE to COMMAND group only);
>   `write_guard._acquire` acquires the C0 receipt on the pooled COMMAND root before R0 (gated on
>   `fixed_principal_binding` COMMAND; direct-sessionmaker tests skip it). Commits: `1a50cd38`,
>   `f8bf6641`, `f8d66b58`. Writer inventory refreshed: 397 writers, 0 joined (`819967a3`).
>
> **UPDATE 2026-12-09 (objective #3 first joined route; repo consolidated in `Arch - Work/BAM`).**
> Work now lives ONLY in the main checkout (branch `claude/central-authority-impl`); old `bam-work`
> worktrees were removed (commits kept on branches; reviews archived in `Arch - Work/BAM-archive`).
> DONE + verified on the owned PG fixture with real restricted COMMAND logins
> (`tests/api/test_joined_route_postgres.py`, 7 tests): `bam_auth.admission_capture_v1` (R0/R1 FOR SHARE
> to COMMIT only; admission/binding/lease merely read, preserving lock order), `identity/joined_runtime.py`
> (default-REJECT boundary, isolated-env boundary + recovery fence, `JoinedCommandRuntime`),
> `core/joined_command.run_joined` (one runner per writer; business `ApiError`s survive as values from an
> isolated savepoint), `projects/joined.py` (create/update/archive; mounted on the routes only when
> `app.state.joined_commands` is set, default OFF), narrow tenant-COMMAND authority-table interface
> (`tenancy.provisioning.install_joined_command_interface`: per-tenant RLS, SELECT, row-lock prerequisite grant (updated_at; every lease write goes through apply_lease_mutation_v1),
> exact lease columns, journal INSERT), first-sight `customer_security_epochs`, and deterministic
> command-first/revocation-first/HTTP-replay proofs. Writers joined: 2 of 399 (projects create/update/
> archive path; `service.*` stays until the runtime is mounted at cutover).
> **Residual / next:** (1) COMMAND can still UPDATE its own lease columns directly: move the lease update
> + journal insert into a reviewed SECURITY DEFINER routine (#4); (2) independent security review of the
> capture routine, RLS policies and grants is REQUIRED before activation (no tester session was reachable);
> (3) production execution boundary + externally leased recovery fence (isolated stand-ins only);
> (4) mechanically migrate the remaining ~380 writers on `run_joined` (refactor each service into
> `apply_*` without commit, add a joined test); (5) BFF app-lease UUID, login sync/invitations, finance,
> derived data, audit PII, D08-D12.
>
> **EXACT NEXT TASK (objective #3 — first real JoinedCustomerCommand on a route, isolated env; needs
> independent review before production activation):**
> 1. Add a reviewed `SECURITY DEFINER` READ routine `bam_auth.admission_capture_v1(issuer,subject,sid,
>    user_id)` returning the CURRENT admission's `issuer_id, principal_id, family_id, principal_security_
>    epoch, family_generation` (for `CentralCapture`) + `lease_id, tenant_binding_revision` (for
>    `prepare_customer_session`), under the SAME R0/R1/binding/epoch guards as `admit_session_v1` (fail
>    closed if stale). Install via a new `install_*` helper; GRANT EXECUTE to the COMMAND group only.
> 2. Build `CentralCapture` + `Binding(issuer,subject,sid,lease_id,client,tenant,generation)` from it.
> 3. Construct the `RecoveryPermit` (ExternalRecoveryPermit, acquired OUTSIDE SQL).
> 4. Implement `assert_execution_boundary_held`: default-REJECT review gate, allowed only by an explicit
>    isolated-env flag (never a production no-op; see `prepare_customer_session` docstring).
> 5. Migrate ONE route (e.g. `projects/service.py::set_members`) to `ports.command(request, business,
>    retain_until, command_digest)` via `prepare_customer_session` (C0 held = `acquire_credential_receipt`).
> 6. Two-connection PG test through the real path (command-first AND revocation-first); flip that writer
>    to `joined` in writers.json only with its tests. Then generalize + batch the 380 unmigrated.
> The BFF server-verified app-lease UUID (AUTH-SEL-2 #1, Next.js/Auth.js) supplies `binding.lease_id` in
> production; in the isolated env use the admission lease_id from routine (1).
>
> **MANDATORY PG GATE: RESTORED GREEN (2026-12-09, commit `078e85fd`).** 538 selected, 537 passed,
> 0 failed, 0 skipped (exit 0). The auth_time-horizon direction was resolved by the owner (ADR 0054:
> keep BOTH the authentication horizon AND epochs). Horizon implemented in the central authority
> (migration 0105 `global_principals.auth_valid_after` + `guard_auth_horizon`); `on09` logout-
> everywhere guarantee preserved. `test_db_routing_on_postgres.py` + `test_write_guard_postgres.py`
> migrated to the central authority; leaked `bam_auth_owner` dropped in teardown. Independent security
> review of the horizon/epoch semantics remains REQUIRED (direction fixed, not approval).
> **Next (objective #3+):** wire trusted proof ingress / joined-command execution into real HTTP+worker
> paths and prove one real business mutation under DB_ROUTING=on with two-connection revocation; then
> classify + migrate the 398 writers; routing-ON acceptance; finance/private-data/D08-D12.
>
> **Still open (resume in this order):** (#2) trusted proof ingress wired to real routes; (#4)
> same-transaction receipt composition wired; (#6) BFF lease bootstrap; (#7) joined-command adapter
> wired to ACTUAL runtime callers — **0/398 writers are `joined`** (adapter+ingress exist with PG
> atomicity tests but only under *synthetic* authority); (#9) narrow authority-table interfaces;
> routing-ON full-stack acceptance; then finance Slice E, derived data, audit PII, D08-D12, browser
> journeys, upstream reconciliation. **First concrete step:** migrate `POST /admin/users/invite`
> through `JoinedCustomerCommand` with a production-auth two-connection revocation race, then
> generalize; flip each `writers.json` entry to `joined` only with its tests. Independent security
> review of the frozen contract + epoch decision remains mandatory (ownership authorizes
> implementation, not self-approval).

Branch `claude/final-acceptance` (descends from PR #1449 `03bac50f`). Migration head
`0103_email_outbox_retention`. Read this with `IMPLEMENTATION-REGISTER.md` and
`docs/security/audit-2026-12-07-traceability.md`.

## Done and proven in this pass (evidence in the register)

PostgreSQL security gate (524 tests, any skip fails, CI job `pg-security`), planner/group
reconciliation, mandatory MFA defaults (real Keycloak + Chromium), outbox hard deletion through a
reviewed platform routine (real restricted login), invitation-expiry routine, route-level revocation
fencing across every mutating route, writer inventory with an evidence-backed `operator_tool`
category, scalability 10..10,000, Linear fixes DIG-7/9/12/13/14/18/19/20, sign-out everywhere, tenant
operator tool and erasure, TLS to PostgreSQL, owner-role refusal, S3 encryption.

## NOT done (genuine, not blocked by an external system)

| Item | State | Why it is not done |
|---|---|---|
| Central authority SQL write core, operator/reset authority, session-family registration, trusted proof ingress, same-transaction receipt composer, joined-command adapter | NOT STARTED | `docs/security/auth-command-boundary.md`: `AUTHORITY_ROUTINE_SIGNATURES` is deliberately empty and says "freeze exact typed SQL signatures, result shapes, journal semantics and actual-role tests before adding any family". 69a986 never produced them (searched every peer branch/worktree; only the already-integrated schema and ports exist). Writing security-critical `SECURITY DEFINER` SQL without that frozen review was refused. |
| Writer migration (398 writers, 0 joined) | NOT STARTED | `joined` requires the adapter above plus a two-connection race test and replay/unknown-commit tests per writer. |
| DB routing ON acceptance of API/login sync/invitations | BLOCKED by the authority core | A tenant principal has no write path to `users`/`invitations` (authority tables) until the joined command exists. |
| Retire interim `user_sessions` (0092) and `write_guard` | NOT STARTED | one-cutover rule: no dual authority. |
| Finance runtime: admission gateway, restricted grants, provider verifier, Slice E | NOT STARTED | design in `docs/database/*`; needs the outer authority boundary first (job entry, not COMMAND credentials). |
| Private/derived data beyond LLM answers (embeddings, graph, chats, exports) | NOT STARTED | `D-EMBED-CACHE-TENANT-WIDE`: no project purge path exists yet to trigger it. |
| Audit PII separation (immutable event vs erasable PII) | NOT STARTED | design decision pending; `identity/erasure.py` scrubs everything mutable, audit rows untouched. |
| D08-D12 recovery wiring; platform-operator session enforcement (strict xfail) | NOT STARTED | |

## Order to continue (dependency order)

1. **Freeze the SQL contract** (needs the auth owner, or an explicit user decision to own it): typed
   signatures for registration, revocation, admission/lease evaluation, joined command entry/publish.
   Write them in `docs/security/auth-command-boundary.md` and get an independent review.
2. **SQL write core** in NEW files `db/auth_write_sql.py`, `db/auth_operator_sql.py`,
   `db/auth_reset_sql.py` (owner `bam_guard_owner`/`bam_auth_owner`, fixed search_path, PUBLIC revoked,
   EXECUTE for one LOGIN per purpose), proven on `scripts/ci/pg_security_fixture.sh` with the actual
   roles (allowed trusted caller, denied generic callers, wrong tenant/login/OID, expiry waits).
3. **Trusted proof ingress** (HTTP/BFF): verify the JWT/nonce/PKCE proof, bind to the C0 receipt.
4. **Joined-command adapter** (`identity/request_adapters.py`, `joined_commands.py`) over the real SQL
   ports; migrate ONE vertical (`POST /admin/users/invite`) end to end with a two-connection
   revocation race, then generalize; each migrated writer flips to `joined` in `writers.json` only with
   its tests.
5. **Cut over**: central authority on, `user_sessions`/`write_guard` retired in one migration; the
   strict xfail `test_session_fencing_every_mutating_route.py[super_admin]` must then pass.
6. **Routing ON** acceptance with `scripts/e2e/real_stack.sh` (add a `DB_ROUTING=on` variant that runs
   `tenancy.provisioning` first); then finance gateway, derived data, D08-D12.

## Verification commands (all local, owned disposable environments)

- `scripts/ci/pg_security_gate.sh` (PostgreSQL gate), `scripts/e2e/real_stack.sh up|run|down`
  (real Keycloak/Auth.js/API/PG/Next; `SESSION_ENFORCEMENT=on PG_SOCKET=... PG_CONTAINER=...`),
  `server/scripts/perf/rls_overhead_bench.py`, `scripts/writer_inventory.py`.
- Never run `pkill -f` with a pattern that appears in your own command line; use PID lists.
