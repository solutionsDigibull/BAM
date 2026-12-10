# Linear bug status (Digibull team, read 2026-12-08)

Each row says what exists on the PR #1449 line and how it was proven. "Real browser" means the
real-Keycloak stack (`scripts/e2e/real_stack.sh`: Keycloak 26.8, Auth.js, API, PostgreSQL, a
production Next build). Nothing here has been run on the hosted test server.

| Issue | Title | Status | Proof / what remains |
|---|---|---|---|
| DIG-5 | Uploads go to localhost:1080 | Fixed on `dev` (`322253fe`), merged | `route.test.ts` dig5 |
| DIG-6, DIG-15 | Sign-out: Keycloak "Invalid redirect uri" | Not reproducible on a correctly imported realm | The realm file registers exactly the post-logout URIs the app sends, and the real-browser journey `e2_5 logout` passes. A hosted realm imported for a different portal host keeps the old URIs (`docs/runbooks/prerequisites.md` #795): run `harden_realm.py` for the new host. |
| DIG-16, DIG-17 | Sign-out does not end the SSO session / a different username opens the admin page | Not reproducible; consequence of DIG-6/15 | Keycloak refuses an invalid `post_logout_redirect_uri` BEFORE ending the session, so a failed logout leaves the SSO cookie. Real browser: after sign-out Keycloak asks for credentials again. |
| DIG-7 | Inviting a user fails: identity provider unavailable | Improved, root cause open | A Keycloak mail failure is now a distinct 503 that says to configure SMTP and keeps nothing (`test_dig7_invite_mail_failure.py`). The real fix (BAM invitation flow, #1265) is not built. Every other Keycloak admin failure is still one 503, but the API log now says which step failed and the likely cause (`why_failed`: token refused -> `KEYCLOAK_ADMIN_CLIENT_SECRET`/`_ID`, token 404 or unreachable -> `KEYCLOAK_INTERNAL_URL`, 403 -> the service account's `manage-users`/`view-users`), and the admin URL is checked for `/realms/` at startup (`test_dig7_keycloak_failure_diagnosis.py`). The hosted server's actual cause is open until its API log is read; a missing `KEYCLOAK_ADMIN_CLIENT_SECRET` still answers 503 without a log line (`NoUserAdmin`, a D1 file). |
| DIG-8 | FDE in two tenants gets "Not found" | Fixed on `dev` (#1448) and by the workspace picker | Real browser `ws_e2e_01..07` |
| DIG-9 | Rule saved with an empty description | Fixed | API 422 (`test_dig9_rule_description_required.py`), form validation (`rule-drawer-required.test.tsx`). Existing blank rules on a server are not cleaned up. |
| DIG-10 | UsernameTooLong alert | Fixed on `dev` (#1444) | |
| DIG-11 | RBAC/Guardrails/Costing tabs: 500 | Not reproducible | A fresh migration to head gives the runtime role read access to `rule_settings`, and an unsaved key answers defaults. Points to the hosted database's migration or grant state; needs the correlation ids in the API log. |
| DIG-12 | Tool Factory CSV has two Status columns | Fixed | `grid-tools.test.ts`: unique header, and an exported file maps back (Status keeps its column, `Entry status` is ignored on import) |
| DIG-13 | Cancelling a knowledge build: intermittent 500 | Fixed (probable cause) | A concurrent worker update raised an unhandled stale-row error; the request now retries once (202 or 409). Two race tests. The cause was inferred from the code, not observed. |
| DIG-14 | Keycloak sign-in page not branded | Fixed for new realms | `render_realm.py` now sets `loginTheme: bullm` on every deployed realm (`test_dig14_login_theme.py`); the committed realm file stays free of it by an existing rule (`test_719_t09`). An already-imported realm needs `harden_realm.py` to set it (69a986's file). |
| DIG-18 | No visible invite button | Fixed | "Invite user" button (`users-screen.test.tsx`) |
| (new) | Sign out everywhere | Built | Portal action + buttons on the projects page and the account menu; real browser `sess_03`/`sess_04` (both browsers ended, Keycloak asks for credentials again). |
| DIG-19 | FDE not logged out for inactivity with the Workbench open | Verified, real browser | `session-lifecycle.spec.ts` sess_01 (server enforcement on). |
| DIG-20 | Idle page does not leave for sign-in | Verified, real browser | `session-lifecycle.spec.ts` sess_02. |
