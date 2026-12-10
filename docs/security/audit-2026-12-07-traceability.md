# Audit 2026-12-07 traceability (authentication, tenancy, database, SMTP)

Source: `AUDIT-auth-tenancy-2026-12-07-detailed.pdf`, a static review of `dev` at `d0a947a6`. This file
maps each finding to what exists on the PR #1449 line. Status words mean exactly this:

- **Built + proven**: code merged on this branch and a test that fails without it.
- **Built, not enabled**: code and tests exist, but the default configuration does not turn it on.
- **Open**: not built. The reason and the blocker are stated.

"Proven" means the named test passes on real PostgreSQL (`bam-ci-proof`) or in-process as stated. It
does NOT mean it has run in a deployed stack. No deployed environment has been touched.

## Risk register

| # | Finding | Status | Evidence / what remains |
|---|---|---|---|
| R1 | RLS missing on ~50 tables | Built, not enabled | Policy catalog and restricted tenant principals (M2-M8). `DB_ROUTING=off` is still the default; acceptance with routing ON is not done. |
| R2 | Bypass GUC settable by any app session | Built, not enabled | `0096_remove_guc_rls_policy`; fixed per-tenant LOGINs. Same routing caveat as R1. |
| R3 | No TLS to PostgreSQL | Built + proven (SBAM DBs) | `db/transport_security.py`, settings refuse a non-`verify-full` URL when deployed; deploy overlay + `compose/postgres/gen-tls.sh` + `pg_hba.deploy.conf`; proof against a real PG16 (verify-full ok, plain TCP, wrong CA and hostname refused): `tests/unit/test_audit_db_transport_and_role.py`, `test_e16_3_deploy.py`. **Open:** Temporal, Keycloak and Langfuse databases are not moved to TLS; not run in the full deploy stack. |
| R4 | No encryption at rest | Partly built | S3 objects are written with server-side encryption (`storage/s3.py`, `S3_SSE`, refused `none` when deployed; `test_storage.py`). **Open:** PostgreSQL/volume disk encryption is infrastructure (LUKS or cloud volume encryption), not code; no decision recorded. |
| R5 | No tenant create/suspend | Built (operator tool) | `identity/tenant_admin.py` + `tenant_cli.py`, audited, suspension ends Keycloak sessions: `test_audit_r5_tenant_admin.py` (12). Deliberately NOT an HTTP API (ADR 0049). |
| R6 | No super-admin path to create an admin | Built (operator tool) + documented | `tenant_cli create --admin-email` / `invite-admin`; `docs/runbooks/tenant-and-super-admin-bootstrap.md`; ADR 0049 written (Proposed). The super-admin role stays non-assignable through the customer API by design. |
| R7 | Invitation flow not connected | Partly built | Membership invitations (existing account joins another tenant) are built and tested. **Open:** the account-creation accept path still does not create the Keycloak user (S2), executor unregistered (S4). |
| R8 | No deletion / erasure | Built (operator tool) + one open decision | `identity/erasure.py`, `tenant_cli erase-user`: requires a prior deactivation, deletes the Keycloak account only when it was the last live membership, scrubs the mirror row, project assignments, invitations and queued mail, writes a PII-free `USER_ERASED` audit row; nothing is half-erased if Keycloak fails (`test_audit_r8_erasure.py`, 5). **Open:** earlier append-only audit rows still hold the address; see "Decisions needed". |
| R9 | `keycloak_sub` globally unique vs multi-tenant FDE | Built + proven | `0097_workspace_memberships`, workspace picker. |
| R10 | API may run as the owner role | Built + proven | `db/role_guard.py`; readiness check `db_role` in deployed environments; tested against real superuser, BYPASSRLS and owner roles. |
| R11 | `sbam_app` has DELETE on users/tenants/projects | Built + proven | `0102_revoke_core_delete` (`test_audit_r11_core_delete_postgres.py`). |
| R12 | Token without `azp` passes | Already satisfied | `require_azp` defaults true and is forced when deployed (`main.py`, A-14). |
| R13 | FDEs have no MFA by default; email-OTP unwired | Open | `render_realm.py --mfa all` exists; default stays `admins`. Policy decision, not code. |
| R14 | `audit_log` NULL tenant not deduped | Built + proven | `0101_audit_platform_idempotency` (`test_audit_log_platform_idempotency_postgres.py`). Hash chain / external export remains open. |
| R15 | Plaintext sensitive columns | Open | Field encryption still only for connections. |
| R16 | Single Temporal namespace, no payload codec | Open | |
| R17 | Uniform session lifetimes | Built, not re-verified here | `identity/session_policy.py` (M8). Not re-tested in this pass. |
| R18 | CSP `style-src 'unsafe-inline'` | Open | Ant Design injects inline styles; needs a measured change. |
| R19 | Expiry and outbox retention sweeps not wired | Built + proven | `SweepIdentityHousekeeping` (daily 03:30 UTC): `test_audit_r19_housekeeping.py`. Outbox retention scrubs recipient and content and soft-deletes (UPDATE only); a hard purge needs `email_outbox` added to `HARD_DELETE`, which is the database owner's decision. |
| R20 | Idempotency store in memory | Open | |

## Roadmap items

| Audit item | Status |
|---|---|
| P0-1 RLS part C | Built, not enabled (R1, R2). |
| P0-2 tenant create/suspend, first admin, ADR 0049, runbook | Built (operator tool, ADR 0049, runbook). |
| P0-3 TLS, owner guard, disk and S3 encryption | TLS built; owner guard built; S3 SSE built; disk encryption open (infrastructure). |
| P1-4 finish #1265/#1267 | Partly: accept-membership page and invitation API built; account-creation executor, dev mail catcher open. |
| P1-5 harden the bypass | Built (GUC removed) but routing is not enabled by default. |
| P1-6 multi-tenant user key | Built (0097). |
| P1-7 erasure | Built (see R8); tenant export/purge tool still open. |
| P1-8 sweeps | Built. |
| P2-9 step-up on routes, MFA for FDE | Open. |
| P2-10 role-based session lifetimes | See R17. |
| P2-11 composite FKs, DELETE revoke | DELETE revoke built; composite FKs open. |
| P2-12 audit hash chain | Open (dedupe built). |
| P2-13 migration checks without the skip variable | Open. |
| P2-14 CSP, Temporal codec | Open. |
| P2-15 test flakiness | Open. |

## Documentation drift (audit section 16)

Corrected: `identity/seed.py` and `identity/router.py` docstrings, `docs/runbooks/prerequisites.md`,
`docs/runbooks/keycloak-admin-service-account.md`, `docs/design/08-api-design.md`,
`docs/uat/admin-uat.md` (no more `POST /admin/tenants`); ADR 0049 written; ADR 0052/0053 present.
**Still stale:** ADR 0003 decision 4 and ADR 0030 line 40 ("no RLS"), `docs/design/09-frontend-design.md`
tenants page, Mailpit leftovers, the e2e title "super-admin on tenants", SF-06 state in the
findings register.

## Decisions needed (not made here)

1. **Erasure vs the append-only audit log.** Audit rows keep emails (`USER_INVITED`,
   `USER_EMAIL_CHANGED`). Options: stop writing emails into new audit payloads and accept legacy rows;
   or per-subject encryption of those fields so erasure destroys the key. Either is a design change.
2. **Hard purge of the outbox** needs `email_outbox` in `HARD_DELETE` (database owner).
3. **Default MFA for FDEs** (`--mfa all`).
4. **Disk encryption** responsibility (host or cloud volume).
