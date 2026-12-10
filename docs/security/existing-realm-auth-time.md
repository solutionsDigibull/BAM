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
