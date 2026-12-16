# Upload-webhook authority RULING (RED, a37f03, 2026-12-12)

Scope: `ingest/service.py::pre_create`, `::post_finish`, `::refuse` — the tusd `pre-create` / `post-finish`
webhook callbacks. Raised by builder 10e850 as a pattern exception (no human session/lease; §10 of
`writer-migration-patterns.md`). This is the RED ruling; it EXTENDS `phase-c-upload-authorization-contract.md`
(which covered masters import/export, not the tus path). Does NOT blanket-authorize signed-token authority
for any other writer — a different sessionless writer returns to RED.

## Ruling: `restricted_identity`, "signed-capability + committed-reservation" specialization — APPROVED subject to R1–R6
These webhooks do NOT fit `joined` (no session/lease exists at a webhook). They ARE `restricted_identity`:
a non-human actor whose authority reduces to a **committed fact + tenant fence**, specialized so the fact is
a committed **reservation row** and the capability is an **unforgeable HMAC token/proof** minted by the
already-authorized joined `request_upload`. Binding requirements:

- **R1 — fixed restricted upload LOGIN + RLS on the DERIVED tenant.** The webhooks run on a fixed restricted
  upload-webhook LOGIN (never the human COMMAND principal, never superuser). The tenant is NEVER taken from
  the webhook caller (tusd has no session) — it is derived from the verified token (`pre_create`) or the
  committed reservation (`post_finish`, `reservation_by_id` system lookup), and that derived tenant MUST be
  bound to the session so RLS confines every statement to it (routed `for_tenant(derived_tenant, …)`). The
  Python ctx fence (`TenantContext(claims.tenant_id, …)`) stands; RLS under the restricted LOGIN is the
  required defense-in-depth. **If a new restricted LOGIN or any grant is needed, that DDL comes to RED
  (like item B).**
- **R2 — authority = unforgeable capability AND committed fact.** (a) HMAC token (`tokens.verify`,
  expiring) binding (tenant, project, user, batch) at `pre_create`; (b) at `post_finish`, the HMAC `proof`
  bound to (slot_id, project_id) OR the legacy token, PLUS the committed reservation whose immutable
  (tenant, project, user, batch) lineage is the fact. Re-verified under the slot lock (`get_for_update`);
  `slot.user_id`/`batch_id` must match; project re-read live; archived/limit refused.
- **R3 — idempotent + replay-safe.** `post_finish` is idempotent on `slot.status` (FINISHED/DUPLICATE ⇒
  return the registered result, no second version); unknown/incomplete/refused ⇒ `None`, no write. One
  version per reservation.
- **R4 — storage-before-register is acceptable here because storage is content-addressed.** `StorageBackend.put`
  keys the object by content SHA-256 and dedupes (`if final.exists()`), so a retried hook never creates a
  second authoritative object; an orphan blob (store ok, register failed) is content-addressed, grants no
  authority, and is reclaimable by `ingest/cleanup.py`. The **DB version registration is the authoritative
  claim** (distinct from the stored bytes, per patterns §4/§7). Do NOT reorder to register-before-store.
- **R5 — audits are committed facts on the derived tenant.** UPLOAD_REJECTED / UPLOAD_ACCEPTED written in the
  webhook's own committed transaction, tenant-derived; a rejection still commits its audit (the
  returned-refusal refactor is correct).
- **R6 — mandatory PG tests:** forged/expired token ⇒ refused, 0 rows; a token/proof for tenant/project A
  cannot touch tenant/project B's reservation or rows even with RLS (cross-tenant fence, positive+negative);
  retried `post_finish` ⇒ exactly one version (idempotent); slot/user/batch mismatch ⇒ ignored; all-rejected
  ⇒ exactly one UPLOAD_REJECTED, 0 reservations.

Build to R1–R6; send me the DDL IF a new restricted LOGIN/grant is introduced (R1). Classify
`pre_create`/`post_finish`/`refuse` as `restricted_identity`, note "upload-webhook authority:
signed token/proof + committed reservation; RLS on the derived tenant; PG <ids>".
