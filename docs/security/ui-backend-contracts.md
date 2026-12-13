# UI backend contracts for the invite/approval frontend (RED-scoped, a37f03, 2026-12-13)

Two read endpoints the frontend (Codex) consumes for the live invite→ACTIVE journey + status display. The
invitation/approval LIFECYCLE itself is already on the baseline (`a2043e0a`: item-B eligibility + onboarding-
routed-invite + SF-13 approval + create_via_runtime). These two add the STATUS surfaces the UI shows. Builder
builds them after the build/certify batch-complete, before system-start roots. Contract shapes are frozen here
so Codex consumes now and the tester rebuilds the API when the committed hash lands.

## 1. Provisioning-operation status GET (initiating-actor / tenant-scoped, concealed-404)
`GET /api/v1/admin/provisioning-operations/{operation_id}` — `Depends(admin)`.
- **Authorization:** the operation's `tenant_id` MUST equal the caller's tenant AND (the caller is the
  operation's **initiating actor** OR an `sbam-admin` of that tenant). Any other caller — wrong tenant, or an
  unrelated actor — gets **404 NOT_FOUND** (concealed; no oracle, same discipline as the account-approval
  confirm route; the acr-less/step-up ordering need not apply, it's a read). A non-existent id → 404 too.
- **Response (200), no secrets, ids/state only:**
  `{ "operation_id": uuid, "source_kind": "INVITATION"|"CREATE"|"PROMOTE", "checkpoint":
  "PENDING"|"PREPARED"|"ACTIVE"|"COMPLETE"|"REFUSED"|"DEACTIVATE_REFUSED", "subject_email": string|null,
  "created_at": iso8601, "updated_at": iso8601, "fence": int|null }`. `subject_email` only for the caller's
  own tenant (already tenant-scoped). NO token, NO lease secret, NO cross-tenant data.
- Read-only (safe method); tenant from the verified route; RLS confines the read. The UI polls it to show
  live invite→provisioning→ACTIVE progress.

## 2. SMTP status GET (operator-scoped, no secret ever)
`GET /api/v1/admin/smtp/status` — `Depends(super_admin)` (platform/operator surface; SMTP is a
platform-wide delivery concern, consistent with SF-F4's operator channel — bind to `azp=sbam-admin` per SF-F2).
- **Response (200), NEVER the password/secret:**
  `{ "configured": bool, "host_set": bool, "from_set": bool, "last_send": { "ok": bool, "at": iso8601|null,
  "error_class": string|null } }`. `configured` = host+from+credentials all present in the worker SMTP env;
  `last_send` reflects the mail relay's most recent attempt health (ok / error class only — never the SMTP
  error body if it could contain an address/secret). NO password, NO full connection string, NO recipient PII.
- Read-only. The UI shows "email configured + healthy" vs "not configured / last send failed" so an admin
  knows whether an invite email will actually go out.
- **Scope note:** this is STATUS only. A write-config API (setting SMTP host/credentials via the UI, moving
  SMTP out of worker env into DB-backed operator config with write-only secret storage) is a SEPARATE, larger
  RED deliverable (new operator write routine + secret-at-rest) — NOT in this contract; SMTP stays env-config
  for now and this endpoint reports its health.

## Classification / RED
Both are read-only, no new SECURITY DEFINER routine, no grant, no RLS change — AMBER (conforming reads under
the existing admin/super_admin guards + RLS). Builder sends the routes + PG/route tests (concealed-404 for
non-owner/cross-tenant on #1; no-secret-leak assertion on #2). The write-config SMTP API, if ever wanted, is
RED (secret storage) and comes separately.
