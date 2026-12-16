# Existing-realm signed auth_time repair

The committed realm file is imported by local Compose. Deployment Compose requires
SBAM_REALM_FILE, rendered by compose/keycloak/render_realm.py from that source. These
are source configuration paths, not proof of what any current staging/production realm
contains. Keycloak import skips an existing realm; updating the source does not repair
one that already exists. No live realm was contacted or changed for this implementation.

The new `harden_realm.py --auth-time-only` mode reads the existing `basic` OIDC scope
and its protocol mappers, then prints a repair plan by default. It changes nothing unless
`--apply-auth-time` is supplied. `--dry-run` always wins over the apply flag. Realm-owner
approval is required before using the apply operation on any real realm. This patch does
not grant that approval, discover a real realm, fetch credentials or execute the command.
The script's pre-existing credential input mechanism is unchanged.

The exact mapper has name auth_time, provider oidc-usersessionmodel-note-mapper, session
note AUTH_TIME, claim auth_time, JSON type long, and access-token, ID-token and introspection
claims enabled. A missing mapper is created inside the existing scope; drift on that exact
mapper is repaired while preserving unrelated config/metadata. Other mappers and client
scope links are unchanged. Missing/duplicate basic scopes, conflicting claim producers,
duplicate mappers or an unidentifiable drifted mapper are refused without writes. An
already matching mapper produces an empty plan. No realm-wide default-scope reconfiguration
or deletion is performed. The existing general hardening/rollback command is unchanged;
the separate auth-time-only mode cannot run rollback or unrelated MFA/SMTP changes.

After an approved repair, the realm owner must separately verify that each intended client
actually receives that basic scope and that newly issued real tokens contain signed integer
auth_time. Old tokens are unchanged. auth_time is authentication recency, not MFA assurance.
Signed ACR/AMR and the explicitly selected privileged policy remain independently required;
this repair neither emits ACR nor relaxes assurance checks.

Offline qualification:44 focused tests pass (0.42s), comprising the new plan/add/repair/
idempotence/refusal/CLI cases and existing realm flag/client regressions. No live Keycloak,
network, Docker, SMTP or credentials were used. Full make check was not run.

The mapper REST read/create/update paths follow the official Keycloak Admin REST API:
https://www.keycloak.org/docs-api/26.8.1/rest-api/index.html

## Existing-realm email_verified repair (#1564)

The identical drift class exists for the `email` client scope's `email verified` mapper:
`--import-realm` never retrofits a realm that already exists, so a realm provisioned before that
mapper was added to the realm file keeps issuing tokens without `email_verified`, and
`invitations/service.py`'s `accept_membership` (`ok = bool(email) and account.email_verified`)
then always takes the `ok=False` branch and 404s. Local dev's `compose/keycloak/seed.sh` already
self-heals this on every restart (`ensure_email_verified_mapper`, PR #1567), but that function is
dev-only by its own docstring and must never run against a staging/production realm.

`harden_realm.py --email-verified-only` adds the equivalent, read-only-by-default reconciliation
for staging/production: it reads the existing `email` OIDC scope and its protocol mappers and
prints a repair plan by default, changing nothing unless `--apply-email-verified` is supplied
(`--dry-run` always wins). The exact mapper has name `email verified`, provider
`oidc-usermodel-property-mapper`, user attribute `emailVerified`, claim `email_verified`, JSON type
boolean, and access-token, ID-token and introspection claims enabled -- the same shape
`seed.sh`'s `ensure_email_verified_mapper` already uses, so there is one definition of what
"correct" looks like, not two. A missing mapper is created inside the existing `email` scope;
drift on that exact mapper is repaired while preserving unrelated config/metadata. Missing/
duplicate `email` scopes, conflicting claim producers, duplicate mappers or an unidentifiable
drifted mapper are refused without writes, same as the auth_time mode. `--auth-time-only` and
`--email-verified-only` are mutually exclusive in one invocation; run them separately.

This patch adds the capability only. It does not discover, contact or change any real
staging/production realm -- running it against one (and separately confirming each portal client's
token now carries `email_verified`) remains a realm-owner action, per issue #1564's investigation.

Offline qualification: the new unit tests (`test_harden_realm_email_verified_mapper.py`) plus the
existing auth_time suite pass together, 40 tests total, no live Keycloak, network, Docker or
credentials used. Full `make check` was not run (this file lives outside `server/`, which is the
only tree that command's ruff/black/mypy steps scope to); `ruff check`, `black --check` and
`mypy --strict` were each run directly against the changed files and introduce no new findings
over the pre-existing baseline for `harden_realm.py` (that file is likewise outside `server/`'s
mypy `files` list and `make check`'s own ruff/black scope).
