# 0048 — Provider-independent SMTP and account provisioning: BAM owns the invitation email, Keycloak keeps its credential mail, a Postgres outbox drained by a Temporal Schedule

- Status: Accepted
- Date: 2026-11-27 (amended 2026-11-28: Mailpit dropped, Google relay verified)
- Related: the "Provider-independent SMTP + account provisioning" epic (reviewer ccfe98, via builder-02), Phase 0 audit `docs/audit/11-smtp-provisioning-audit.md`, ADR 0002 (one realm with Organizations), ADR 0045 (Keycloak realm SMTP, `resetPasswordAllowed`/`verifyEmail`, #795), ADR 0005 (identity and tenancy), ADR 0016 (in-app notifications, C-43)

## Context

SBAM has no email sender of its own. Today all mail is Keycloak's: a deployed realm's `smtpServer`
is rendered from `SBAM_SMTP_*` env (`compose/keycloak/render_realm.py`), and Keycloak sends the org
invitation, password-setup/reset, email-verification and MFA-enrolment messages. Dev used to route Keycloak
to Mailpit (`compose.override.yaml`, `mailpit:1025`); that catcher is gone (see Amendment); the
deployed realm uses the real relay. In-app
notifications (`server/contracts/sbam_contracts/notifications.py`) are explicitly "in-app only — no
email, SMS or webhook sender", and that invariant must stay true.

Account provisioning today: a tenant admin calls `invite_user()` (`identity/service.py`), which
delegates to Keycloak's **organization invite** (`users.invite → kc_id`); the BAM `users` row is
created `INVITED` before first login and becomes `ACTIVE` on first sight. BAM sends nothing and does
not own the invitation message, its token, its expiry, or its acceptance.

The epic needs a **provider-independent** email path: a generic SMTP transport with no provider
names in business logic, swappable between SMTP servers (a Google/Workspace relay, or any other) by
**env config only**, driving a BAM-owned invitation flow. Spec constraints: no new infrastructure
(Temporal only — no Redis/Celery/RabbitMQ; Redis here is Langfuse-only); no public self-registration;
tenant isolation (404, never 403); invitation tokens stored hash-only, single-use, constant-time,
per-tenant unique, rate-limited, no enumeration; outbox with masked logging and idempotency;
Keycloak's own mail bypasses the outbox and must be documented (spec rule #4); membership activates
only after authorized acceptance **and** verified email (spec rule #8).

The Phase 0 audit found the implementation shape is already in the repo twice: the IdP-sync outbox
(`User.idp_sync_pending_at` set in the change's transaction, drained by `converge_pending` on a
one-minute Temporal **Schedule**, `workers/identity/idp_sync_relay.py`) and the SOW approval relay
(`workers/sow/approval_relay.py`: `@startup_for` creates a Schedule, `overlap=SKIP`,
`catchup_window`, activity calls an API-layer function). The email dispatcher is the same pattern.

## Decision

### 1. Ownership split — BAM owns the invitation email, Keycloak keeps credential mail (resolves C1)

- The admin invites in BAM. BAM **ensures the Keycloak user exists** via the least-privilege service
  account **without triggering Keycloak's organization-invite email** (create/ensure the account and
  org membership directly; do not use the `users.invite` path that sends mail).
- BAM **enqueues the invitation email** into its own outbox, carrying a **BAM** invitation token and
  a link to the BAM accept endpoint.
- The user accepts (atomic, single-use); BAM then **hands off to Keycloak for credential setup**
  (password/MFA), which Keycloak emails from its own realm SMTP domain.
- **Accepting the BAM invitation token proves the recipient controls the address**, so on accept BAM
  sets the Keycloak user's `emailVerified=true` via the service account. This satisfies rule #8's
  "verified email" **without** a redundant Keycloak verify-email message: Keycloak then handles only
  password/MFA setup, and verification mail is never doubled up.
- **Membership activates only after authorized acceptance AND verified email** (spec rule #8) — the
  acceptance itself is the verification (above).
- **Keycloak's mail bypasses the BAM outbox, by design.** Password-setup/reset, email-verification
  and MFA-enrolment stay Keycloak's, sent from the realm `smtpServer` (ADR 0045, #795). BAM's outbox
  never sees them; this split is the documented boundary.

### 2. Email is a separate subsystem, not an in-app notification (resolves C2)

`contracts/notifications.py` is **not touched**. Email contracts live in their own new file(s) under
`server/contracts/`. The "in-app only" notification invariant remains true because email is a
distinct subsystem, not a notification sender.

### 3. Generic SMTP transport + env config + production startup validation (resolves C3, C6, C7)

- One generic SMTP transport. **No provider names** (Google, Workspace, SES…) appear in business
  logic; provider choice is entirely the SMTP host/port/credentials in env.
- **Reuse the existing `SBAM_SMTP_*` env vars** — one config surface, matching the env-only-swap goal
  (`SBAM_SMTP_HOST/PORT/FROM/FROM_NAME/USER/PASSWORD/STARTTLS/SSL`). Only the **worker dispatcher**
  opens SMTP and holds the credentials; the **API only enqueues** and never connects to SMTP.
  Credentials come from env/Docker secrets only, are never written to a file and never logged.
- **Production startup validation** (fail fast, before draining): transport security must be
  `starttls` or `tls` — reject `security=none`; require auth **or** an explicitly declared
  unauthenticated relay; reject a dev host (e.g. `localhost`, `127.0.0.1`) when running in
  a production profile. Dev has no SMTP host at all: `SBAM_SMTP_HOST` stays empty and the relay holds
  (see Amendment).
- Email bodies are **Jinja2 templates under `server/templates`** (no ad-hoc file I/O).

### 4. Postgres `email_outbox` + `invitation`, both `TenantOwned`, drained by a Temporal Schedule (resolves C4 shape, C5, C8)

- Two new tables, both `TenantOwned` (indexed `tenant_id`, served through the base repository,
  cross-tenant/unassigned → **404 never 403**):
  - **`email_outbox`** — one row per message to send; states `pending → sending → sent`, or
    `failed → dead` (§5). Attempt count, `next_attempt_at` (backoff + jitter), and an idempotency
    key so a retry never double-sends.
  - **`invitation`** — a **dedicated, audited table** (not the state-machine service: it is
    token-driven, not a pipeline stage, and this avoids a D3 SM hot-file change). Lifecycle
    PENDING → ACCEPTED / EXPIRED / REVOKED, single-use, with the token **hash** (never the raw
    token), per-tenant-unique address, 7-day expiry, and acceptance audit. **Single-use is enforced
    by one atomic conditional** `UPDATE … WHERE state='PENDING' RETURNING`, so concurrent accepts
    yield exactly one membership. Audit via `record()` on `INVITATION_SENT` / `INVITATION_ACCEPTED`
    / `INVITATION_EXPIRED` / `INVITATION_REVOKED`.
- **Dispatcher** = a new Temporal Schedule relay modelled on `idp_sync_relay.py` /
  `approval_relay.py`: `@startup_for` creates/converges the Schedule (idempotent per worker),
  `overlap=SKIP`, `catchup_window`, a deterministic workflow handing `workflow.now()` to an activity
  that calls an API-layer `drain_outbox()`. Row selection uses `FOR UPDATE SKIP LOCKED` so parallel
  workers never grab the same row. **No Redis/Celery/RabbitMQ** — Temporal only.
- **Alembic:** single head today is `0073_upload_reservation_path`. **One reversible** revision for
  both tables, generated right **before merge** (after merging `upstream/dev`) to avoid a second
  head. Never `alembic merge`.
- The accept-invite endpoint is exposed as a module `router` (auto-discovered); **never** registered
  in `main.py`.

### 5. Token and secret handling — raw token only in the link, hash-only at rest, outbox holds it transiently (the open point the reviewer flagged)

- The **raw** invitation token appears **only** in the email link. Only its **hash** (e.g. SHA-256)
  is persisted long-term in `invitation`. Lookup on accept hashes the presented token and compares in
  **constant time**; the raw token is never stored in `invitation` and never logged.
- Tokens are high-entropy (CSPRNG), **single-use** (marked consumed atomically on acceptance),
  per-tenant unique, expiring, and **rate-limited**; acceptance **never enumerates** (an invalid,
  expired, consumed or wrong-tenant token returns the same indistinguishable failure, in **constant
  time regardless of outcome** — mirror the A-05 / `RevokedSession` no-leak reasoning).
- **Expiry and rate limits** (all env-configurable): invitation **TTL 7 days**
  (`SBAM_INVITATION_TTL_SECONDS=604800`); **resend cooldown 60 s**, **max 5 resends/day per invitation**;
  **create rate-limit ≈ 20/hour per admin/tenant**.
- **How the outbox holds the raw token transiently:** the raw token (and the rendered body) live in
  the `email_outbox` row only long enough to send. On transition to `sent` **or** `dead`, the row's
  **token and rendered-body fields are nulled** (the idempotency key stays, for dedup + audit), so no
  durable store ever keeps a usable raw token. A **retention sweep deletes `sent`/`dead` rows older
  than 30 days** (`SBAM_OUTBOX_RETENTION_DAYS=30`); the idempotency key persists until then. SMTP
  credentials and the raw token are **masked in all logs**; failures log the outbox row id, masked
  address and error class, never the token, body or password.
- **Bounce/failure (MVP, synchronous SMTP only):** a transient failure (connection, 4xx) →
  backoff+jitter retry; a permanent failure (5xx) or **N = 5 attempts exhausted** → `dead`, writing
  an `EMAIL_FAILED` audit (masked address + error class, never token/body). The dead-letter state is
  surfaced in the admin invite UI with a **resend** action. **Async DSN/bounce parsing is explicitly
  out of MVP** (future work).

### 6. Scope boundary (resolves C4 ownership)

This epic spans lanes — identity+API (D1), contracts+worker relay (D3), compose/env (D2) — so the
decomposition is **plan-pending** and confirmed with Manish before any build; Phase 1 is released by
the reviewer. **No public self-registration**: the only way in is an admin invitation.

## Consequences

- BAM owns the invitation message, token, expiry and acceptance; the invitation email is branded and
  provider-independent. Keycloak's credential mail (setup/reset/verify/MFA) stays Keycloak's and
  bypasses the outbox — a deliberate, documented two-path design.
- A provider swap (one SMTP server → another) is an **env change only**; no code or
  business-logic change, matching the portability goal.
- New durable surface: `email_outbox` + `invitation` tables and a new worker Schedule relay — but
  **no new infrastructure** (Temporal and Postgres already run). The relay inherits the proven
  idempotency/backoff/no-double-send properties of the existing relays.
- New secret surface limited to the worker: `SBAM_SMTP_PASSWORD` now reaches the dispatcher as well
  as Keycloak. Production startup validation refuses an insecure or dev transport in prod, so a
  misconfiguration fails fast instead of sending cleartext or to a dev host.
- New env vars (D2, `compose/.env.example` with safe defaults): `SBAM_INVITATION_TTL_SECONDS=604800`,
  `SBAM_INVITATION_RESEND_COOLDOWN_SECONDS`, `SBAM_INVITATION_RESEND_MAX_PER_DAY`,
  `SBAM_INVITATION_CREATE_PER_HOUR`, `SBAM_INVITATION_ACCEPT_PER_MINUTE`, `SBAM_INVITATION_ACCEPT_URL`
  and `SBAM_OUTBOX_RETENTION_DAYS=30`. `SBAM_SMTP_*` is reused.
- `invite_user()` changes from "Keycloak sends the org invite" to "ensure the Keycloak user silently,
  then enqueue the BAM invitation email" — the one behavioural change to the existing provisioning
  path; its audit trail gains invitation/email events.

### Proposed story decomposition (by concern; contract PR first, each a small PR)

1. **Contract PR** — new email + invitation contracts (own file; D3-owned, lands first).
2. **Models + migration** — `email_outbox` + `invitation` (`TenantOwned`), one reversible Alembic rev.
3. **Invitation service + accept endpoint** — token issue/accept (hash-only, single-use, constant-time, no enumeration), module `router`.
4. **SMTP transport + templates** — generic transport, prod startup validation, Jinja2 under `server/templates`.
5. **Worker relay** — Temporal Schedule dispatcher (`FOR UPDATE SKIP LOCKED`, backoff+jitter, masked logging), modelled on `idp_sync_relay.py`.
6. **Wire `invite_user` enqueue** — ensure Keycloak user without org-invite mail, enqueue invitation email, activate on accept+verified.
7. **Compose/env, drop Mailpit** — reuse `SBAM_SMTP_*`, add the `SBAM_INVITATION_*` defaults, remove the dev catcher (D2, #1266).
8. **Frontend** — admin invite UX against the BAM flow; loading/empty/error/forbidden states.
9. **Security/E2E** — tenant/IDOR (404), token enumeration/replay/expiry, rate-limit, prod-config-refused, outbox idempotency.
10. **Portability docs** — how to swap SMTP providers by env only; the Keycloak-vs-BAM mail boundary.

## Resolved open questions (reviewer, 2026-11-27)

- **Token expiry + rate-limits** — invitation TTL 7 days (`SBAM_INVITATION_TTL_SECONDS=604800`, env); resend
  cooldown 60 s, max 5 resends/day per invitation; create rate-limit ≈ 20/hour per admin/tenant
  (configurable); constant-time regardless of outcome (§5).
- **Invitation lifecycle** — a dedicated audited table, **not** the state-machine service; single-use
  via an atomic `UPDATE … WHERE state='PENDING' RETURNING`; audited `INVITATION_SENT/ACCEPTED/
  EXPIRED/REVOKED` (§4).
- **`email_outbox` retention** — keep the `sent`/`dead` row with token **and** rendered body nulled
  (idempotency + audit); sweep `sent`/`dead` rows older than 30 days (`SBAM_OUTBOX_RETENTION_DAYS=30`);
  the idempotency key persists until swept (§5).
- **Bounce/failure (MVP)** — states `pending/sending/sent/failed/dead`; synchronous SMTP only;
  transient → backoff+jitter retry, permanent (5xx) or 5 attempts → `dead` + `EMAIL_FAILED` audit,
  surfaced in the admin invite UI with a resend action; async DSN/bounce parsing is future work (§5).

## Amendment 2026-11-28 — Mailpit dropped; Google relay verified (#1266)

- **Verified (reviewer, 2026-11-28):** the Google Workspace SMTP relay works as the deployed
  transport, reached through `SBAM_SMTP_*` with no provider name in code. A provider swap stays an
  env change.
- **Mailpit is removed** as a dev target (the `mailpit` service, its `keycloak-seed` dependency,
  `MAILPIT_PORT`, and the Mailpit-reading integration tests). It was only ever the dev stand-in; the
  provider-independent design is unchanged.
- **Dev has no mail catcher.** `SBAM_SMTP_HOST` is empty in dev, so:
  - Keycloak's own mail is off (`keycloak-seed` clears `smtpServer`) and self-service password reset
    is off;
  - the worker relay **holds** (no connection, no send) while `SBAM_SMTP_HOST` is empty;
  - a BAM invitation email is inspectable as its `email_outbox` row
    (`SELECT to_email, subject, state FROM sbam.email_outbox`), in state `PENDING`.
- **Deployed realms** keep the Google relay: `render_realm.py` / `harden_realm.py` set Keycloak's mail
  server from `SBAM_SMTP_*`, and the worker relay sends BAM's invitation email through the same server.
- **Tests:** the two integration tests that read Mailpit now assert the BAM invitation through
  `email_outbox`; Keycloak's own reset mail is asserted only against a realm that has a mail server
  (deployed only).
