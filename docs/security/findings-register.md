# Security findings register

E15.3 (#137). Every security finding from the suites in `server/tests/security`, the scanners (Trivy,
gitleaks, Bandit, ZAP baseline) and reviews, with its severity, owner and status.

**Release rule:** no release (a production promotion, #148) while a **Critical** or **High** finding
is `open`. `accepted` means a documented exception with an end date (for Trivy:
`.trivyignore.yaml`, whose entries CI stops honouring after `expired_at`). An expired acceptance
counts as `open`.

**How to use it:** add a row when a suite, a scanner or a review finds something; never delete a row.
Change `status` to `fixed` with the PR, to `accepted` with the exception and its end date, or to
`false positive` with the reason. Severity is the scanner's, or for a review finding: Critical
(tenant data exposed or code execution), High (a control bypassed), Medium (defence in depth
missing), Low (hygiene).

Last reviewed: 2026-12-12.

## Open and accepted

| ID | Finding | Source | Severity | Owner | Status | Tracking |
|---|---|---|---|---|---|---|
| SF-01 | CVE-2023-45853 zlib1g (minizip overflow), no fixed Debian package; 7 images | Trivy | Critical | D1 | accepted until 2027-02-18 | `.trivyignore.yaml` |
| SF-02 | CVE-2025-7458 libsqlite3-0 integer overflow, no fixed package; 6 images | Trivy | Critical | D1 | accepted until 2027-02-18 | `.trivyignore.yaml` |
| SF-03 | CVE-2026-58016 libglib2.0-0 GDBus introspection, no fixed package; sbam-worker | Trivy | Critical | D1 | accepted until 2027-02-18 | `.trivyignore.yaml` |
| SF-04 | CVE-2026-6653 libxml2 crafted-XML DoS, no fixed package; skill-runtime | Trivy | Critical | D3 | accepted until 2027-02-18 | `.trivyignore.yaml` |
| SF-05 | High findings in the Debian bookworm base images: about 100 to 115 per Python image have no fixed package, 4 to 13 per image have one. The CI gate is Critical only. | Trivy (CI run 44687992262) | High | D1 | open | Rebuild on a newer base image; then gate High with the same exception file |
| SF-07 | Bandit Medium: B108 `/tmp` paths in `build/gates/import_gate.py`, `sandbox/cube_backend.py` (2), `settings.py`; B104 bind-all in `staging/egress_proxy.py`. No High. | Bandit 1.9.4 | Medium | file owners | open | Not gating (`sast.yml` gates High) |
| SF-08 | ZAP baseline warnings: Cross-Origin-Resource-Policy header missing (90004) x3 and X-Content-Type-Options missing (10021) x3 are **fixed by #995** (`SecurityHeadersMiddleware`, every answer); Non-Storable Content (10049) x8 stays: the API's `no-store` on authenticated JSON is intended (A-15) | ZAP baseline (run 44630792047) | Low | D1 | open (10049 accepted: intended) | #995 |
| SF-09 | A sandbox run with a blocked egress attempt still passes if its cases pass (the attempt is recorded) | `test_e13_2_blocked_egress_in_a_passing_run_does_not_fail_it_but_is_kept` | Medium | D3 | open, decision | #917 |

## Fixed

| ID | Finding | Source | Severity | Owner | Fixed by |
|---|---|---|---|---|---|
| SF-F1 | A token from the admin portal client (`azp=sbam-admin`) was accepted on the FDE API: `aud` was checked, `azp` was not | E15.3 token suite (strict xfail in #889) | High | D1 | #917 (`core/auth.py`) |
| SF-F2 | High-entropy test literals tripped gitleaks | gitleaks | Low | D3 | #905 (literals removed from history) |
| SF-F3 | **Mandatory-approval OTP can never be delivered (product defect, fails closed).** Worker `sbam_workers/mail/templates.py` `EMAIL_TEMPLATES` allows only `invitation`; the approval path queues `template=account_approval` (`approval_mail.py`), so `render_email` refuses it ("unknown email template") → `PermanentSendError` → ACCOUNT_APPROVAL outbox rows DEAD, no retry. A real admin can never complete approval. No leak (no code → no approval → no admin). Template files exist (`server/templates/email/account_approval.*.j2`). | Tester 262a6c email-OTP run @ 420f5e1c | Medium | B1 | **fixed `45f197c7`** (allow-list `account_approval` = {code,target_email,tenant_name}, render+relay SENT tests; RED-verified vars match templates + queued context, code is the only sensitive var, allowlist drops the rest); awaiting tester real-SMTP OTP acceptance against the committed fix (scratch Mailpit run doesn't count) |
| SF-F2 | **Portal isolation must be SYMMETRIC (spec-owner decision, 2026-12-12).** FDE-portal tokens (`azp=sbam-fde`) must not reach admin APIs even for dual-role principals; admin-portal tokens (`azp=sbam-admin`) must not reach FDE APIs (already SF-F1). Hardening of the `core/auth.py` guards (admin/fde/super_admin/admin_or_fde bound to their portal client; super-admin via sbam-admin; service identities via internal(), no bypass). Contract: `symmetric-portal-isolation-contract.md`. | Spec-owner decision via review (a37f03) | Medium | — | **impl RED-APPROVED** (core/auth.py +24/-6, guards-only, oracle-free; closes the fde generic bypass); builder commits on green PG gate + two-direction tests; tester runs both-direction + t01 two-case acceptance against the SF-F2 commit |
| SF-F1-OBS | **Portal scope WAS one-directional (now superseded by SF-F2).** `fde()` refuses `client_id == ADMIN_PORTAL_CLIENT`; `admin()` is role-gated only. So a dual-role user's FDE-portal token reaches admin routes (`/admin/projects` 200) — the role is genuinely held, no escalation (fde-only → 403; admin-client on FDE → WRONG_PORTAL). Tester 262a6c SF-06 matrix (2026-12-12). **Spec-owner decision (not a blocker):** should admin routes ALSO require the admin portal client (refuse fde-client tokens) to make the portal a symmetric boundary and shrink the blast radius of a stolen fde-portal token for dual-role users? Changing it is a behavior change needing its own tests; preserved as-is pending decision. | Review (a37f03) | Low | — | observation — by-design today; hardening candidate, awaiting spec-owner call |
| SF-06 | A dual-role (`sbam-admin`+`sbam-fde`) user got 403 `WRONG_PORTAL` on FDE calls after a portal switch because the session kept the admin client's token. | Review of #917 | Medium | D1 | `f51b49d9` (#950, **Closes #927**): the Admin→FDE switch signs in through the FDE client (client `actions.ts`/`portal-shell.tsx`; tests `switch-portal.test.ts`, `portal-shell.test.tsx`); plus `04297216` (#1471) upstream silent portal switch + prompt-only sign-in (`signin-prompt-1471.test.ts`). All in baseline. Backend correctly refuses admin-client tokens on the FDE API (SF-F1). Remaining: browser/Auth.js runtime acceptance on the running stack (tester). |
| SF-13 | Generic routes granted/elevated to `sbam-admin` with acr-2 and no approval (invite_user, update_user elevation, invitations.create + membership, routed twins). | Review of approval executor | Medium | B1 | Enforcement: `guard_privileged_grant` wired into all four vectors (legacy + routed); approval->executor path (direct `create_target_invitation`, not `apply_create`) stays the only privileged-grant chokepoint and is unaffected. `require_admin_approval: auto\|on\|off` is **secure-by-default** (`auto` = enforced whenever SBAM_ENV is deployed), resolver `admin_approval_required`; dev/CI resolve off (additive baseline), deployed resolves on. A deployed environment **cannot silently disable** it: `REQUIRE_ADMIN_APPROVAL=off` is refused by a settings validator when SBAM_ENV is deployed (`off` is a dev-only compatibility exception). ENABLED in the disposable local stack (`compose.dev.yaml` REQUIRE_ADMIN_APPROVAL=on). Verified: `test_sf13_admin_approval_enforcement.py` (8 passed: ON refuses invite+membership+user-invite / elevation blocked / demotion+no-op pass / super-admin 422 / secure-default resolver) + 98 regression + PG gate 866. |
| SF-12 | Project-scoped in-app notifications were not re-authorized on read: `NotificationRepository._mine` scoped by tenant + `user_id` only, so any former project member could still read that project's notifications. Link/data stayed holder-bound (C4c); project-membership authorization was bypassed on the read. | Review of C4 relay (substitute reviewer) | High | B1 | `b0b4c259`: `_entitled` filter (project rows gated on CURRENT recipients() authority; relay lock-free). Tests `rel07`, `test_notifications_read_boundary.py`. Awaits independent tester verification (c43bb1). |
| SF-11 | The export package was not in the secrets-never-leak check (skipped until #905 merged) | `test_e15_3_secrets_never_leak.py` | Medium | D3 | #917 (zip bytes and every entry checked) |
| SF-10 | A PostgreSQL reserved word (`user`, `select`) had the shape of a table name and passed the ISATVON 1.4 rules; only the schema step refused it | `test_e15_3_sql_identifier_injection.py` | Low | D3 | #992 (one reserved-word list in `sbam_contracts.schema_sql`, used by both) |
