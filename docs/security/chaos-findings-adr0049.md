# Chaos / red-team results: ADR 0049 steps a-d (#1272 head 5fdeeb89)

Scope: T41 (allow-list, revocation), T41b (audit, uniform refusal), T43 (browser proxy deny list), T44
(escalation). Out of scope, deferred by f6927a to #1279: azp restriction (step e) and acr/auth_time (step f).

## Result: no exploitable vulnerability found in steps a-d

| ID | Sev | Finding | Owner | Status |
|---|---|---|---|---|
| A-001 | Process | Migrations `0075_super_admin_grants` (#1272) and `0075_email_outbox_invitations` (#1274) both have `down_revision = 0074_tenant_system_settings`. Whichever merges second creates a second Alembic head. | Whoever merges second | OPEN: re-parent before merge; never `alembic merge` |

## Checked, held
- **Postgres privileges (real PG 16, scratch DB, all migrations to head, role `sbam_app`):** `INSERT`, `UPDATE`, `DELETE` and `TRUNCATE` on `sbam.super_admin_grants` are all `permission denied`; `SELECT` works. `information_schema.role_table_grants` lists `sbam_app` with `SELECT` only. The owner role holds the writes.
- **Revocation (T41):** removing a grant denies the next request with the same valid token; revoking one subject leaves another granted; an empty list denies all four platform routes.
- **Exact match:** upper case, padded, newline-suffixed, dash-stripped, truncated, extended, `%`/`_` wildcard and empty subjects are all refused through the API; the SQL port refuses upper/padded/LIKE/NUL/overlong/U+2010 subjects without raising.
- **Role source:** `Super-Admin`, `super-admin ` (trailing space), a top-level `roles` claim, `groups`, `resource_access` client roles and a `super_admin: true` claim all get 403.
- **Uniform refusal (T41b):** on every platform route, "not granted" and "role missing" give the same status, body and headers (apart from correlation id) and each writes its own audit reason. Nothing ran behind a refusal (no org created, no tenant row).
- **Escalation (T44):** the database can never add `super-admin` to a token (`effective_roles`); invite and user-patch refuse `super-admin` roles; no API module other than the operator CLI imports a grants writer.
- **Proxy (T43):** 5 methods x 16 variants (case, empty/leading/trailing segments, decoded `.`/`..`, `%2f` in a segment, `;` params, trailing dot, encoded/fullwidth letters, backslash, NUL, CRLF) x 3 routes: each was refused (404 or 400) or forwarded to a path that is not a platform route. `X-HTTP-Method-Override`, `X-Original-URL`, `X-Rewrite-URL` and `X-Forwarded-For` are not forwarded. Anonymous gets the same 404.

## Notes (not findings)
- A not-granted caller costs one DB read, a role-missing caller does not, so the two refusals differ by a few milliseconds. The caller already holds the role in that case, so nothing new is learned. Low value; not tested.
- The in-process test uses SQLite; the Postgres privilege check above was run by hand and is not automated. An integration test against the compose stack belongs to `make test-int`.
