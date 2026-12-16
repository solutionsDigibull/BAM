# RED contract — users-mirror login (item B: `SqlUserDirectory.sync/_insert/_refresh`)

Status: **RED — requirements FIXED (reviewer a37f03, 2026-12-12).** Concrete `bam_auth.mirror_login_v1`
DDL + grants + PG acceptance tests are **pending builder (c51a8e) submission and RED sign-off BEFORE the
build lands.** A new SECURITY DEFINER routine is RED by the writer-migration contract; this doc is the
contract it must conform to, not an approval of an implementation.

Supersedes the in-flight finding confirmed by 518a07 in `identity/service.py` (~485–580).

## The finding (confirmed in code)
`sync()` runs the first-login token→users-row mirror on every authenticated request (cache miss), on the
request session, as the tenant COMMAND principal under routing. Two authority defects:

1. **Unverified activation.** `_refresh` flips `INVITED → ACTIVE` (the membership activation) whenever
   `row.status == INVITED`, gated on nothing but a valid token. For the **non-provisioning
   (invitation-accept / admin-invite)** path — where `invitation_creations_for_subject` returns no binding,
   so the `sync()` provisioning guard is skipped — this activates a tenant membership on first request for a
   subject whose Keycloak mailbox is **not** verified. Violates the account↔Keycloak invariant (which the
   provisioning path already enforces at `provisioning_provider.py:219`, `platform_access.py:230`).
2. **Request-path row creation.** `_insert` (self-registration row creation) is only *incidentally* blocked
   under routing by the `row is None and user.via_context` deny. A non-`via_context` request with no row and
   no binding falls through to `_insert`, creating a membership row on the request path. Must be **explicitly
   refused** (fail-closed), not incidentally blocked.

## Requirements (non-negotiable; the build conforms to these)
R1. **Activation is gated on `email_verified = true` AND an eligible invitation/provisioning state** for
    `(subject, tenant)`. "Eligible" = an ACTIVE/COMPLETE provisioning binding (already enforced by the
    `sync()` guard) **or** a live invitation record for this address/tenant in an accept-eligible state.
    Token presence alone never activates. The check and the `INVITED→ACTIVE` write are **one conditional
    UPDATE** (no TOCTOU) — the `update_user_if(..., when=…)` #429 shape, extended with the `email_verified`
    + invitation-state predicate in the SQL `WHERE`, so parallel first-requests converge and exactly one
    activation audit fires.
R2. **Fail-closed on a non-eligible row.** If `email_verified` is false or there is no eligible
    invitation/provisioning state, the metadata mirror (R3) may still run but the row **stays INVITED** and
    `sync()` returns **no granted roles** for that request (not `row.portal_roles`). No authority is granted
    to a subject the database has not activated. (Confirm current unconditional `return
    frozenset(row.portal_roles)` is tightened to gate on `status == ACTIVE`.)
R3. **Metadata mirror stays low-authority.** `email`, `display_name`, `last_session_id`, `last_login_at`
    may mirror on the request path as today (conditional UPDATEs; one `USER_EMAIL_CHANGED` per change, one
    `LOGIN` per new session). These grant no authority and are unchanged in shape.
R4. **`_insert` is explicitly refused under routing (fail-closed).** Request-path membership-row creation is
    forbidden under the COMMAND principal; row creation belongs to the provisioning/invitation joined
    commands. The refusal is explicit (detect routed/COMMAND principal → `_deny` + refuse), never reliant on
    `via_context`.
R5. **Shape = `bam_auth.mirror_login_v1` SECURITY DEFINER routine**, tenant-bound (tenant from the session
    context / COMMAND principal, **never a free parameter** — same discipline as the other authority
    routines), idempotent, that in ONE statement does: the 3 metadata-column mirror + the R1-gated activation
    + ONE audit on the COMMAND principal (tenant-fenced `audit_id`). No new grant beyond the routine's own
    EXECUTE to the COMMAND principal; `users` writes scoped to exactly the mirror/activation columns.
    (Alternative considered — defer the mirror to a tenant_job + read-only request path — is **rejected**:
    it breaks first-request role availability. The routine is the approved direction, pending DDL review.)

## PG acceptance tests required before the delta comes to RED
- Unverified-email first request on an INVITED row ⇒ **0 activation**, row stays INVITED, `sync()` returns no
  roles. (both invitation-accept and admin-invite origins)
- Verified-email first request with an eligible invitation/provisioning state ⇒ **exactly one** activation +
  **one** activation/LOGIN audit on the COMMAND principal.
- Self-registration (no invite, no binding, no row) under routing ⇒ **refused, 0 writes**.
- Parallel first-requests of the same new session ⇒ exactly one `LOGIN`, exactly one activation (#429).
- Cross-tenant / tenant-mismatch ⇒ refused (unchanged), 0 writes.

## Flow (same as authority(9))
Builder sends: the concrete `mirror_login_v1` DDL + grants, the `writers.json` delta for sync/_insert/_refresh
(+ `update_user_if` if its classification changes), and the PG tests above. RED (a37f03) reviews the DDL
against R1–R5, then it lands. Until then: **do not build ahead.**
