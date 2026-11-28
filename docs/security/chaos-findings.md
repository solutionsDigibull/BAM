# Chaos / red-team findings (SMTP + provisioning epic, #1268)

Defensive testing of our own system. One row per finding. `Test` is the repro; a confirmed gap is an
`xfail(strict=True)` test carrying the finding id, so fixing it turns the test red until the marker
is removed. Status: OPEN / FIXED / ACCEPTED.

| ID | Sev | Area | Finding | Test | Root cause | Fix owner | Status |
|---|---|---|---|---|---|---|---|
| F-001 | Low-Med | outbox contract | `EmailMessage.subject` accepts CR, LF and U+2028. The stdlib `email` policy refuses CR/LF at send time, so this is not header injection on its own, but a tenant/inviter name that reaches the subject becomes a poison-pill row that can never send (retry, then dead-letter). | `test_e9_t10_subject_with_line_break_is_refused` | Contract validates only `max_length` | e5dfef (fold into Story 3/4; no separate issue) | OPEN |
| F-002 | Low | outbox contract | `EmailMessage.template` accepts `../..`, absolute paths and control characters. Jinja's loader blocks traversal, so unexploitable today; the contract should still allow a plain template name only. Re-test once the renderer lands (T10b). | `test_e9_t10_template_name_is_a_plain_name` | Contract validates only `max_length` | e5dfef (re-check when the renderer lands, Story 4; no issue) | OPEN |
| F-003 | Medium | invitations | One live invite per (tenant, email) is enforced in the service only (migration 0075 says so). Two concurrent creates for the same address can both see "no live invite" and insert two PENDING rows. Not yet confirmed against the service: T12c (integration, concurrent) will confirm once #1262 lands. | `test_e9_t12_the_database_enforces_one_live_invite_per_address` | No partial unique index on `(tenant_id, email) WHERE state = 'PENDING'` | e5dfef (migration 0075, before merge) | OPEN, issue #1277 (concurrent test T12c to follow) |

## Checked, no finding
- Recipient header injection (CR/LF, comma list, angle bracket, quoted local part): refused by the `Email` contract.
- Address variants (case, whitespace, tab) normalize to one address; Unicode and full-width look-alikes are refused, not folded.
- `invitations` has no raw-token column; `token_hash` is unique and 64 chars.
- `InvitationAccept.token` refuses empty, short, long, spaced, newline, path, padded and non-string tokens before any lookup.
- `email_outbox` idempotency key is unique per tenant, in the model and in migration 0075.
