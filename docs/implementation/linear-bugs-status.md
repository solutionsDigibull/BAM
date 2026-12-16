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
| AUTH-01 | Missing inline tenant selection | Fixed: enabled by default, provisioned by `make up` | Root cause was a deployment-config gap, not a code defect: the whole picker (`client/src/app/(auth)/workspace/workspace-picker.tsx`, `client/src/app/api/workspace/route.ts`, `identity/workspace_router.py`) already worked, gated off by two unset switches. Both now default on: client `WORKSPACE_SELECTION` (`compose/compose.yaml` sbam-web, default `on`) and server `settings.workspace_selection` (`core/settings.py`, default `on`). `workspace_context_key` is auto-provisioned by `make up` (`Makefile` `provision-workspace-key`, persisted in `.workspace/state/`, never in `compose/.env.example`) and mounted as a Docker secret in deployed environments (`compose.deploy.yaml`, `scripts/check-secrets.sh`). A missing or invalid key now fails only the two workspace endpoints closed (503, `identity/workspace_router._signer_or_fail_closed`) instead of a quiet 404 that reads as "feature disabled" — `main.default_auth` never crashes the rest of the app over it. Real browser `ws_e2e_01..08` (08 is new: the key survives an API process restart); backend `tests/unit/test_auth01_workspace_signer_provisioning.py`, `tests/unit/test_settings.py` (`test_auth01_*`), `tests/api/test_workspace_selection.py` (`test_auth01_*`, `test_ws_a_context_without_a_configured_signer_fails_closed_not_silently_off`). See also the AUTH-01 row in the register below: this closes the "may no longer hold" question its rebase note raised. |
| HOST-01 | Hosted behaviour differs from local | Likely explained by AUTH-01, not independently verified | The same two switches were unset on every environment alike, so a hosted deployment and a laptop would both have silently run with tenant selection off — consistent with, but not proof of, this being the whole story. Re-check against the actual hosted server once it runs this fix. |

## User-reported product bugs (reviewer register, opened 2026-12-16)

Reported by the owner this release cycle. Not yet root-caused unless noted. Builder/tester columns filled in as assigned; update this table in place rather than filing a separate report.

| ID | Issue | Expected correction | Severity | Status | Assigned | Root cause / evidence |
|---|---|---|---|---|---|---|
| AUTH-01 | Missing inline tenant selection | Unified BAM login experience with authorized tenant selection | P1 | Open: depends on the routing profile | 79b8dc | Tenant selection (picker, `/api/workspace`, API `/workspaces`) is part of the `routing` compose profile (`WORKSPACE_SELECTION=on`, per-tenant DB routing, BFF attestation), deliberately not in the base dev stack: there a two-org account (fde-ab) lands on `/projects` with no picker and tenant routes 404 (verified live 2026-12-16). Not a code defect on the base stack. Keycloak's own organization step never shows for the FDE portal by design (DIG-8: the FDE client does not request the `organization` scope; the app's `/workspace` picker is the one picker; the admin client keeps Keycloak's default scopes), so it is not a missing or vestigial mechanism. Retest with `make up PROFILES=routing` is deferred (it would recreate the shared stack and re-harden the realm; the host has little free RAM/disk); instead the selection code is checked by `server/tests/api/test_workspace_selection.py` and the two client route tests (tester 333914 ran them 2026-12-16: server 18 passed, client 41 passed, 0 failures; this checks the code with selection ON, not a live routing stack). The Keycloak step is enabled in the realm browser flow but runs only for a client that requests `organization`; the FDE client's scope is `openid profile email` (asserted by `client/src/auth-scope-dig8.test.ts`), so it does not fire for fde-ab: enabled, deliberately not triggered. If the hosted app was affected, whether it runs the routing profile with its required secrets is a deployment-config question (see HOST-01), not answerable from this repo. |
| AUTH-02 | Sign-in redirects to a dead-end page | Correct authentication continuation and destination routing | P1 | Pending tester repro | 79b8dc / 333914 | Not reproduced on any path run by 79b8dc (fde-a2, admin-a, super-admin, fde-ab all land usable pages). Candidates: the second Keycloak credential page (AUTH-04) reads as a dead end; fde-ab on the base stack (AUTH-01). Waiting for exact steps/URL from 333914; no fix until then. |
| AUTH-03 | Separate Keycloak login screen | Seamless BAM-branded authentication using supported OIDC mechanisms | P2 | Closed: by design | 79b8dc | Keycloak sign-in is an OIDC redirect to the realm's own themed pages; the BAM card collects only the username. Revisit only if the #1559 redesign changes the architecture. |
| AUTH-04 | Credentials requested twice | Eliminate duplicate authentication initiation and callback loops | P1 | Root-caused; mitigation committed, full fix = #1559 | 79b8dc | Reproduced live (2 credential POSTs for admin-a, super-admin at the neutral `/login`): the FDE-client leg authenticates, `auth.ts` signIn refuses admin roles and redirects to `/login/continue?workspace=admin`, a second OIDC leg through the admin client with no `login_hint`, so Keycloak asks username and password again. Mitigation `137311c3` (`login_hint` carried to the second leg) VERIFIED LIVE 2026-12-16 on the compose stack running this branch (79b8dc, real Chromium): with the hint Keycloak continues silently from its existing session, so admin-a at `/login` needs ONE credential entry (was two) and lands `/admin/projects` with roles [sbam-admin]; fde-a2 at `/login?workspace=admin` likewise lands `/projects`. The same continuation started WITHOUT the hint still shows Keycloak's empty login page (isolated on the same build). Caveats: this is the unhardened dev realm; a realm that enforces a higher assurance level for the admin client (the routing profile's `harden_realm.py --mfa all`) may still prompt, which `/login/continuing` now explains ("You may be asked to confirm your password"). The single-entry design stays with #1559. |
| AUTH-05 | FDE login opens Admin after Admin logout | Correct stale identity, role and session handling | P0 | Not reproduced as filed; second M8 trigger found | 79b8dc / dac266 | Not reproduced via plain Sign out, and dac266 (real browser) found no bypass: an explicit sign-in always forces `prompt=login` and neither portal serves a session without sign-in. The dev account `fde-a1` also holds `sbam-admin` in the shared realm (not in the seed), which makes an FDE login legitimately open Admin; use FDE-only accounts (fde-a2, fde-b1, fde-ab). Related finding: wrong-portal credentials are another trigger of the M8 continuation (second credential page), see AUTH-04 and AUTH-08. |
| AUTH-06 | Incorrect Admin/FDE authorization separation | Strict backend validation of requested portal and current role | P0 | Not reproduced as filed | dac266 / 79b8dc | dac266: no bypass; both portals redirect to `/login` without a session and no session cookie results from wrong-portal credentials. 79b8dc: an admin-only session on an FDE URL gets a real 403 page and the API refuses cross-role calls (403). Backend validation of portal/role was not separately audited beyond that. |
| AUTH-07 | Incorrect portal-switch mechanism | Replace with the approved authenticated multi-account switching architecture | P1 | Design kickoff required before build | ead4c7 (investigation) | Tracked as its own epic, issue #1559 — full spec there, separate workstream from this release |
| AUTH-08 | Misleading wrong-portal authentication errors | Secure, understandable error handling | P1 | Copy fixed; explanation page built (stopgap); real fix #1559/M8 | 79b8dc | (1) Copy: the WrongPortal refusal now says "This account has no access to a BAM workspace. Ask your Admin for access." (`181d9f7b`), correct for accounts whose roles open no workspace. (2) Separate gap, reported by dac266 and reproduced by 79b8dc (fde-a2 at `/login?workspace=admin`): wrong-portal credentials correctly trigger `/login/continue`, which shows a second Keycloak credential page with no explanation of why the user is asked again (the headless view of it is a blank card). Completing it works (lands `/projects`, role sbam-fde). It needs an explicit explanation state: stopgap built (`/login/continuing`, an in-app page "One more step" saying the account belongs to the <Admin|FDE> portal, with a Continue button that starts the existing `/login/continue`; unit-tested and seen live); the real fix stays with the M8 continuation work/#1559. The portal-switch page for dual-role accounts belongs to AUTH-07. (3) #1565: dac266 confirmed twice (zero-role and unrecognized/4th-role accounts, both portals) that the `WrongPortal` error branch itself is currently unreachable — `rolesOf()`/`parseRoles()` filters roles down to the `ROLES` allowlist before the `roles.length === 0` check, so those accounts take the pre-existing `NoRole` path instead. Documented with a comment at the branch rather than removed, #1569. |
| AUTH-09 | Incorrect unauthorized organization handling | Explicit access refusal without silent tenant substitution | P0 | Closed: no defect | 79b8dc | No silent tenant substitution. Real sessions: fde-a2 (tenant A) selecting tenant B and a random tenant id both answered 404 "Workspace refused"; the proxy API afterwards returned only that account's own data; fde-ab (two orgs, none selected) got no tenant data. Code: `/api/workspace` forwards the choice to the API, which validates membership; the UI sends `x-bam-workspace-id` so a stale page gets 409 rather than being re-pointed. Not exercised: the success path with selection ON (routing profile). |
| AUTH-10 | Inconsistent tenant/workspace selection | Consolidate authentication and workspace selection flows | P2 | Dead-end link fixed; selection itself profile-dependent | 79b8dc | dac266 confirmed: with `WORKSPACE_SELECTION` off the "Choose a workspace" button on `/projects` links to `/workspace`, which 404s and bounces back, a loop. Fixed: the server page passes whether selection is on, and without it the landing shows "Ask your Admin to check your workspace access." and no link (new test fails on the old code). Unit-tested only, not seen in a live build. The picker flow itself exists only in the routing profile (see AUTH-01). |
| PERF-01 | Extremely slow hosted application | Measure and resolve actual performance bottlenecks | P1 | Fixed-partial: one static-asset encoding gap; root cause still open | dd2ca9 (after release docs) | `compose/proxy/Caddyfile` lacked encoding on the `{$SBAM_AUTH_HOST}` Keycloak site. Added `encode zstd gzip` there. The main portal site already receives compressed responses from Next.js, so encoding there would be redundant. No Caddy-proxied SSE/WebSocket route was found. Static analysis only; no live before/after test because the host had about 1.2 GiB free. Hosted DB timing, N+1 queries and other causes remain unmeasured. |
| HOST-01 | Hosted behaviour differs from local | Verify deployment configuration and actual runtime behaviour | P1 | Reported, not yet investigated | dd2ca9 (after release docs) | — |

Haiku testers (333914, dac266) assigned to independent real-browser reproduction of AUTH-01 through AUTH-10 in parallel with 79b8dc's investigation, plus open-ended exploration per issue #1560's checklist.

**2026-12-16 update, rebase onto fresh `dev`:** the AUTH-10 fix (`7128ff60`, the dead-end-link gate) was dropped during this rebase — `dev` now ships `client/src/app/(auth)/workspace/page.tsx` + `workspace-picker.tsx` + `client/src/app/api/workspace/route.ts`, a real workspace-selection implementation that did not exist when AUTH-01/AUTH-10 were investigated. The "`/workspace` 404s" premise behind both rows may no longer hold on current `dev`; needs fresh reproduction before either row is closed.

**2026-12-16 update, AUTH-01/AUTH-02/AUTH-10 fresh reproduction:** the fresh reproduction this note called for landed as `fix/workspace-selection-default` (AUTH-01 row in the table above). The "deliberately gated behind the routing profile" conclusion above no longer applies: `WORKSPACE_SELECTION`/`settings.workspace_selection` now default on in the base stack and `workspace_context_key` is auto-provisioned, so the picker runs without the `routing` profile. This closes AUTH-01 and AUTH-10 (the dead-end "Choose a workspace" link) and AUTH-02 (dead-end after sign-in for an FDE account with no resolvable tenant — same root cause). Verified live: admin-a/admin-b both get 200 on workspace select after a fresh sign-in. A dormant admin-role lockout (an `auth_time` realm-mapper gap, unrelated to AUTH-01's own fix) was found and fixed in the same branch; see that PR for detail. Not re-verified here: AUTH-02's exact originally-reported repro steps, since 333914 never supplied them.

## Owner-only hosted verification (PERF-01, HOST-01)

No agent in this fleet has staging/production access (credentials, kubeconfigs, SSH). PERF-01 and
HOST-01 cannot be closed from this repo alone — someone with real hosted access must run the
commands below and report back what they show. Replace `<STAGING_PORTAL_HOST>` / `<STAGING_AUTH_HOST>`
(or the `PROD_*` equivalents) with the real `SBAM_PORTAL_HOST` / `SBAM_AUTH_HOST` values for the
environment being checked (`compose/.env.example` documents these two separate hostnames: portal/API
traffic vs. Keycloak-only).

### PERF-01 — hosted DB/API timing

**1. Edge/app timing breakdown**, several samples per path, mirroring the existing
`curl -w '%{time_total}'` pattern already used in `ops/ci/acceptance.sh`:

```bash
for path in /login-fde /login-admin /api/v1/projects /health/ready; do
  echo "=== https://<STAGING_PORTAL_HOST>$path ==="
  for i in 1 2 3 4 5; do
    curl -s -o /dev/null -m 20 \
      -w 'code=%{http_code} dns=%{time_namelookup}s connect=%{time_connect}s tls=%{time_appconnect}s ttfb=%{time_starttransfer}s total=%{time_total}s bytes=%{size_download}\n' \
      "https://<STAGING_PORTAL_HOST>$path"
  done
done

# confirm PR #1562's Caddy compression actually reached the auth host:
curl -sI -m 15 "https://<STAGING_AUTH_HOST>/realms/bullm/.well-known/openid-configuration" \
  | grep -i '^content-encoding\|^content-length'
curl -s -o /dev/null -m 15 -w 'total=%{time_total}s\n' \
  "https://<STAGING_AUTH_HOST>/realms/bullm/.well-known/openid-configuration"
```

What each result means / the fix:
- `dns`/`connect`/`tls` make up most of `total`, consistently across every path → network/edge layer
  (DNS, TLS handshake, CDN), not app code. Nothing to change in this repo; escalate to hosting/network.
- `ttfb` is large while `dns`/`connect`/`tls` are small, and it's worse on `/api/v1/projects` than on
  `/health/ready` (no DB query) → points at a specific endpoint's DB work. Go to step 2 below.
- `content-encoding` header is missing on the auth-host response → PR #1562 hasn't actually been
  deployed/rebuilt in this environment yet (the proxy image needs rebuilding via `xcaddy`, per that
  PR's own unverified-live caveat) — redeploy the `sbam-proxy` image before measuring further.

**2. DB query timing**, run on the host itself via the already-running `postgres` Compose service
(never pulls the DB password off-box; `docker compose exec` reuses the container's own env):

```bash
ssh deploy@<STAGING_HOST>
cd /opt/sbam/releases/current
docker compose -f compose/compose.yaml exec postgres sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\timing" \
   -c "EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM projects WHERE tenant_id = '"'"'<a real tenant uuid>'"'"' ORDER BY created_at DESC LIMIT 20;"'

# what is actually running right now, and for how long:
docker compose -f compose/compose.yaml exec postgres sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
   "SELECT pid, now() - query_start AS duration, state, query FROM pg_stat_activity WHERE state != '"'"'idle'"'"' ORDER BY duration DESC LIMIT 20;"'
```

What each result means / the fix:
- `EXPLAIN ANALYZE` shows a sequential scan on `projects` (or another hot table) with a large actual
  time, where an index should apply → add the missing index via a new Alembic migration
  (`server/api/sbam_api/` model + migration, D1-owned per the hot-file table, `migrations/env.py`
  single-head rule applies).
- `pg_stat_activity` shows long-running queries stacking up under load → look for a missing connection
  pool limit or an N+1 pattern in the endpoint named in `query`; fix in the owning module, not a
  generic tuning change.
- Both come back fast and empty → the bottleneck is not the DB; re-focus on step 1's edge/app timing,
  or on Bifrost/LLM call latency (`server/workers/sbam_workers/llm/http.py`) if the slow path is one
  that calls out to Bifrost/OpenRouter.
- Note: `pg_stat_statements` is not enabled anywhere in this repo (no migration creates the extension),
  so an aggregate "top N slowest queries" view isn't available without a `shared_preload_libraries`
  change and a Postgres restart — that's a config change needing its own approval/maintenance window,
  not a read-only check; don't do it as part of this diagnostic pass.

### HOST-01 — hosted-vs-local mismatch

**Step 0 (do this before anything else, and before deploying PR #1568 to any hosted environment):**
run the PERF-01-adjacent #1564 check (full command block posted as a comment on
[issue #1564](https://github.com/solutionsDigibull/BAM/issues/1564)) against this same realm first.
If it reports the `auth_time` mapper missing, apply that fix in the same change as #1568, or every
hosted admin account will hard-lock out of workspace selection the instant it's turned on — the exact
regression PR #1568 found and fixed in local dev.

**1. Confirm today's (pre-#1568) hosted config matches the diagnosed cause:**

```bash
ssh deploy@<STAGING_HOST>
cd /opt/sbam/releases/current
docker compose -f compose/compose.yaml exec sbam-web sh -c 'echo "WORKSPACE_SELECTION=$WORKSPACE_SELECTION"'
docker compose -f compose/compose.yaml exec sbam-api sh -c \
  '[ -n "$WORKSPACE_CONTEXT_KEY" ] && echo "WORKSPACE_CONTEXT_KEY: present" || echo "WORKSPACE_CONTEXT_KEY: MISSING"'
```

What each result means:
- Both off/unset → confirms HOST-01's cause is this same deployment-config gap (expected today, since
  #1568 is unmerged and undeployed); no code divergence between hosted and local.
- Either is already set in a way that doesn't match "both off" → the mismatch isn't just this gap;
  re-open the investigation rather than assuming #1568 alone will fix HOST-01 here.

**2. Post-deploy verification, run only after PR #1568 AND the #1564 fix (if needed) are merged and
deployed to this environment:**

```bash
docker compose -f compose/compose.yaml exec sbam-web sh -c 'echo "$WORKSPACE_SELECTION"'   # expect: on
docker compose -f compose/compose.yaml exec sbam-api sh -c \
  '[ -n "$WORKSPACE_CONTEXT_KEY" ] && echo present || echo MISSING'                        # expect: present

# as a real signed-in admin, confirm workspace selection actually works end to end (needs a real
# browser session cookie — capture it from devtools, or drive the flow with a Playwright script like
# the existing client/e2e/stack/*.spec.ts suite):
curl -s -o /dev/null -w 'code=%{http_code}\n' -b "authjs.session-token=<REAL_SESSION_COOKIE>" \
  -X POST "https://<STAGING_PORTAL_HOST>/api/workspace" -H 'Content-Type: application/json' \
  -d '{"tenant_id": "<a tenant this admin account actually belongs to>"}'
```

What each result means / the fix:
- Still off/missing after deploy → PR #1568 didn't actually land in this environment's running
  containers — check `make up`'s `provision-workspace-key` target ran, and that the secret is in
  `/etc/sbam/secrets/` and mounted per `compose.deploy.yaml`/`scripts/check-secrets.sh`.
- `200` for a membership the account actually holds, and a non-200 (not a crash) for one it doesn't →
  HOST-01 is resolved by #1568; update this row to "Fixed, verified hosted" with the date/operator and
  the realm checked.
- The admin account gets locked out of workspace selection entirely (repeated failure, no recovery) →
  the #1564 `auth_time` mapper gap is live on this realm and wasn't fixed before #1568 was deployed;
  apply `compose/keycloak/harden_realm.py --auth-time-only --apply-auth-time` immediately (see the
  #1564 issue comment for the exact command) — this is the identical dev regression PR #1568 already
  found once, repeating here.
- `503` → `WORKSPACE_CONTEXT_KEY` is present but invalid/unreadable by the API process; check the API
  log line from `identity/workspace_router._signer_or_fail_closed` for the parse error, and the secret
  file's mode/contents under `/etc/sbam/secrets/`.

All of the above is **100% owner action required** — nothing in this section has been run against a
real hosted environment, and neither PERF-01 nor HOST-01 should be considered resolved until it has.

## SF-06 real-browser acceptance: run 2026-12-16 (agent-run, local dev stack)

Script: `scripts/e2e/sf06_acceptance.sh` (untracked at time of run). Run id `sf06-20261216T174635Z`.
Evidence: `.workspace/evidence/sf06-20261216T174635Z/` (per-step logs, `SUMMARY.md`).
Harness fixes applied before this run (no test changes): `EVID_DIR` made absolute; `--screenshot` removed from Playwright flags (not a CLI option).

| # | Item | Verdict | Notes |
|---|---|---|---|
| 00 | grant-dual-role | PASS | |
| 00 | ensure-fde-project | PASS | |
| 01 | portal-switch (`e01-portal-switch.spec.ts`, test_sf06_t01) | FAIL | Timed out at 10 min on `page.waitForURL`; retry also failed. |
| 02 | logout-all (`sf06-logout-all.spec.ts`, test_sf06_t02) | FAIL | Failed on first attempt and on retry (~20 s each). |
| 03 | session-expiry (`sf06-session-expiry.spec.ts`) | FAIL | Ran ~25 min. |
| 04 | dig8-org-picker (`sf06-dig8-org-picker.spec.ts`) | FAIL | |
| 05 | logins-wrong-portal (`e01-logins.spec.ts`, e15_1_t01) | PASS on retry | First attempt timed out at 10 min; retry passed in 7.3 s. Treat as flaky, not confirmed green. |
| 06 | acr2-stepup (`sf06_acr2_check.py`) | FAIL | Token acquisition via `kc_authcode.py` failed (admin-a, acr=2). Not diagnosed. Helper writes TOTP state to `/tmp/bam-sf06-totp`, outside the `.workspace/` policy. |

Open hypothesis (not confirmed): `compose/compose.yaml` does not forward `WORKSPACE_CONTEXT_KEY` into `sbam-api`, which would make workspace selection fail on every local-stack run. Items 01–04 are workspace/session flows and may share that cause. A fix is in progress on branch `fix/compose-workspace-context-key-forwarding`. Re-run items 01–04 after it lands and record whether they pass. Until then, treat them as failing.

Not verified: the manual `/login-fde` M8 continuation check (needs a human-observed browser; see `docs/security/integration-status.md`).

## Deferred and closed design decisions (hosting-readiness, 2026-12-17)

Decided by the Reviewer under the hosting-readiness deadline. Recorded here so they are not reopened before launch without new evidence.

**Conflict-table detection before SOW generation: DEFERRED, not built.** The BAM_input_eval-main reference implementation's own reports flag it as unresolved: conflict resolution does not fully reach ISATVON, clarify runs before the conflict table so a settled question is still asked, and measured results were mixed (a slight regression on one dataset). Shipping known-buggy behaviour under a hosting deadline is the wrong trade, so this needs a design pass first (where it lives: a new Temporal activity or a new Bifrost alias) before any implementation. Revisit post-launch.

**Value-based clarify (ranked by value of information, capped at 2) vs the current checklist-style `sow-clarify` v1.0.0: KEEP the checklist-style default.** The reference's own measurements show checklist-style wins on real client documents, while value-based wins only on synthetic/generated datasets. Production traffic is real documents, so the current default is the empirically better choice and this is not a gap to close. Revisit only if real-world data shows value-based winning in production.

### SF-06 follow-up (2026-12-17): after merge of origin/dev 55d4f0d7 and stack recreate

Stack: `make up` re-run on merge commit `55d4f0d7`. `sbam-sbam-api-1` now has `WORKSPACE_CONTEXT_KEY` set (before: unset). `compose/compose.yaml` line 509 forwards it on origin/dev. So the "WORKSPACE_CONTEXT_KEY never forwarded" gap is closed on dev, and the earlier container simply predated the merge.

- Item 06 (acr2-stepup), root causes:
  1. Harness: Keycloak login POST failed with "Restart login cookie not found" because the helper fetched the form from `127.0.0.1:8080` but Keycloak issues its form action on `localhost:8080` (cookie scope). Fixed in `scripts/e2e/sf06_acr2_check.py` and `sf06_acceptance.sh` (default to `localhost`). TOTP state moved from `/tmp/bam-sf06-totp` to `.workspace/state/sf06-totp`.
  2. Environment/realm: the live `bullm` realm has no `acr.loa.map`, no `acr` client scope, and no acr defaults on `sbam-admin`/`sbam-fde`. So no token carries `acr`. Token acquisition now works, but the positive case returns `acr=None` and the admin write returns 403; the negative case returns 403, not the expected 401. Result: FAIL. Not fixed. Applying the acr config means running `compose/keycloak/harden_realm.py --mfa all`. Its dry run also changes the password policy, binds a new browser flow for every login, and records audit events. That is a realm-wide change that needs owner sign-off. Also: the harness uses the dev-only `sbam-swagger` client, which has no acr scope; the portal client `sbam-admin` gives the same `acr=None` result today.
- Items 01–04: re-run started 2026-12-17 20:36Z with `E2E_BASE_URL=http://localhost:3100`. Results pending at the time of writing. The 4 failures from run `sf06-20261216T174635Z` stay recorded as FAIL until this re-run reports. Log: `/tmp/claude-1000/sf06-recover/rerun.out`.
- Item 05 (wrong-portal): first attempt timed out at 10 min, retry passed in 7.3 s. Not re-run. Still flaky, not confirmed green.
- Re-run result, item 01 (`e01-portal-switch`, 2026-12-17 20:36–20:56Z, after API key fix): FAIL again (1 failed, ~20 min incl. retry). The stale-container explanation does NOT account for item 01. Treat as an app-level or test-level defect until shown otherwise. Items 02–04 re-run started 20:56Z, result pending in `/tmp/claude-1000/sf06-recover/rerun.out`.
- Item 01 diagnosis (2026-12-17, observed, not root-caused): the failing step is the first sign-in in `keycloakLogin` (`client/e2e/stack/stack.ts:54`), `waitForURL(/\/realms\/bullm\//)` after clicking "Sign in" on `/login-fde` in a fresh browser context. A probe (temp spec, removed) with the same steps recorded the navigation chain `/login-fde -> /login-fde -> /login -> /login`, final URL `http://localhost:3100/login`, with the page alert "Username or email is required". The FDE sign-in never reaches Keycloak. The username was filled, so the input value may not be reaching the form. Next: confirm whether the username is lost on submit (page-side) or the `/login-fde` route redirects to `/login` before Keycloak. This is the same redirect family as the open M8 continuation finding in `docs/security/integration-status.md`, but that link is a hypothesis, not confirmed.
- Items 02–04: still not finished at 2026-12-17 20:57Z. Results to be recorded when `RERUN_DONE` appears.
- **Item 01 verdict (2026-12-17): test-harness timing, not an app regression (confirmed by manual probe).** Evidence: (1) `/login-fde` is the legacy M8 route and redirects to `/login` by design (`client/src/app/(auth)/login-fde/page.tsx`, `lib/login-routing.ts`). (2) The original spec filled the username field before hydration; the fill was cleared and the form posted an empty username ("Username or email is required"). (3) The same steps with a wait for the redirect and network idle reach Keycloak (`client_id=sbam-fde`) with no alert. **Fix applied:** `client/e2e/stack/stack.ts` `keycloakLogin` now waits for `/login` and network idle before filling. This is a shared helper, so it affects every stack spec. Item 01 re-run after this fix is still pending.
- **Item 02 (`sf06-logout-all`): FAIL, a candidate app defect, not a timing artefact.** Both browser contexts logged in successfully. After "Sign out everywhere", the other session's API call still returned 200 where 401 was expected, for the full 15 s predicate window (`sf06-logout-all.spec.ts:42`). The login step worked, so this is not the fill-timing issue. Needs investigation of server-side session revocation for other sessions of the same account.
- Items 03–04: still running in the background (item 03 started 20:57:23Z, before the helper fix; item 04 will start after and use the fixed helper).
- **Item 02 root cause (2026-12-16 UTC, evidence-based): local dev stack runs with session enforcement OFF, so "Sign out everywhere" revokes nothing except the calling session. Configuration, not a logout-code regression on this stack. Not yet proven on a deployed environment.**
  - API log: `POST /auth/logout-all` returned 204 at 20:56:36.876Z and 20:57:09Z, `tenant_id: null` (account branch). Then `GET /me` and `GET /projects` for the same account kept returning 200 (20:56:37 onward).
  - Settings: `SBAM_ENV=development`, `db_routing` default `off`, `session_enforcement` default `auto`. `auto` enforces only on a deployed env (`core/settings.py`, `main.py:131`). So `enforcing` is False and `main.py:193` uses `NoSessionGate`.
  - `NoSessionGate.admit` returns None (allows all). `NoSessionGate.revoke_all` returns 0 (`core/auth.py:430`). Only `auth.revocations.revoke(sid)` runs for the calling session. That fits the observed behaviour exactly.
  - Database check (read-only): `sbam.global_principals`, `principal_identities`, `global_session_families` and `account_sessions` all have 0 rows on this stack. The account admission SQL (`bam_platform.account_admit_v1`) has never run here.
  - The SQL logic itself looks right on paper: `account_revoke_all_v1` bumps `principal_security_epoch` and `auth_valid_after`, and `account_admit_v1` DENYs on both. It is not exercised locally, so this is not proof it works.
  - Next: decide whether to enable enforcement on the dev stack (`SBAM_SESSION_ENFORCEMENT=on`, which needs `workspace_config` and identity bootstrap) to exercise item 02 for real. Otherwise item 02 is blocked on the deployed environment. Not changed in this pass.
- Timestamp note: all runs in this section are 2026-12-16 UTC (host and container clocks agree). Earlier entries labelled "2026-12-17" are the same run window and should read 2026-12-16.
- **Item 02 decision (2026-12-16): implemented but unverified in this environment; needs deploy-time verification** (same category as PERF-01/HOST-01). Turning on `SBAM_SESSION_ENFORCEMENT=on` locally needs `workspace_config` and identity bootstrap (issuer, principal and session-family rows) that this stack does not have, so it is a side-quest, not a quick check. The revocation path (`account_revoke_all_v1` / `account_admit_v1`) remains unexercised here.

### SF-06 final verdicts (2026-12-16, close-out of the SF-06 track)
| Item | Verdict | Evidence |
|---|---|---|
| 01 portal-switch | **Harness timing bug, fixed** (not an app regression) | Username filled before hydration, cleared on submit. Fix: `client/e2e/stack/stack.ts` `keycloakLogin` waits for `/login` and network idle. Re-run with the fix still pending. |
| 02 logout-all | **Implemented but unverified in this environment; needs deploy-time verification** | Local stack runs `NoSessionGate` (session enforcement off by design). Only the calling session is revoked. See the item 02 root-cause entry above. |
| 03 session-expiry | **FAIL (re-run)**, unexplained | Idle-warning element not visible; 11.1 min and 14.0 min; retry also hit Playwright artifact-copy `ENOENT` errors. Not investigated further (time box). |
| 04 dig8-org-picker | **t01 FAIL, t02 PASS** | t01: `[name="kc.org"]` organisation picker not found on the Keycloak page. Probable cause: the local realm lacks Keycloak organisation config (same realm-config class as item 06). Not verified. t02 (single-org FDE never asked) passes. |
| 05 wrong-portal | **Flaky, unconfirmed** | First attempt timed out at 10 min, retry passed in 7.3 s. Not re-run. |
| 06 acr2-stepup | **Blocked on owner** | Live realm lacks acr config. Fix is `compose/keycloak/harden_realm.py --mfa all`, which needs owner sign-off (realm-wide flow and password-policy change). Harness host and TOTP path fixed. |
