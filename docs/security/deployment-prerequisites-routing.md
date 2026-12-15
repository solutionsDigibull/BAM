# Deployment prerequisite: per-tenant database routing is mandatory (A3, owner decision 2026-12-13)

`Settings` refuses to load when `SBAM_ENV` is deployed (anything outside development/test/ci) and `DB_ROUTING` is not `on`
(`off` is the legacy shared-engine path; `shadow` still serves requests from it). There is no override flag.

Before the first deployed start you need: the provisioning of the fixed LOGIN principals and RLS barriers
(`scripts/e2e/provision_routing.py` is the rehearsal recipe), `DB_ROUTING_CONFIG` (0600 JSON), `SESSION_ENFORCEMENT=on`,
`WORKSPACE_CONTEXT_KEY`, the operator / workspace / invitation-accept LOGIN configs, and Temporal workers on the JOB principals.
Dev and CI keep `DB_ROUTING=off` as a development-only compatibility mode; the legacy users-mirror and first-sight row creation
are reachable only there. Tests: `tests/unit/test_routing_required_when_deployed.py`.

## Additions for the 2026-12-15 reconciliation

A deployed start now also needs, in addition to the list above (each enforced by `Settings` or by a startup check except where noted):

- `JOINED_COMMANDS=required`: `Settings` refuses any other value when `SBAM_ENV` is deployed (owner decision 2026-12-14, `core/settings.py`). There is no override.
- `SESSION_ENFORCEMENT=on` stays a manual check: nothing refuses `off` (see the routing-ready preconditions in `docs/runbooks/deploy.md`).
- Migration head `0123_super_admin_grants` applied, and **at least one row in `super_admin_grants`**: the table starts empty and, with no row, every super-admin route refuses (ADR 0049). Add the first operator by SQL as the schema owner (`docs/runbooks/tenant-and-super-admin-bootstrap.md`). The runtime role cannot write it.
- Tenant email-domain policy tables (`0120`) exist after `migrate`; the policy itself is configured per tenant by the admin, with no default beyond what the migration installs. Behaviour of an unconfigured tenant was not re-verified for this document.
- The finance gateway stays off: it is pre-activation (owner-gated) and not a deployment prerequisite. Do not enable it in a deployed environment without the owner decision recorded in `docs/RELEASE-2026-12-15.md` §5. The daily retention purge is already scheduled by the ingest worker and needs no setting. There is no HTTP erase route: user erasure is the operator CLI `tenant_cli erase-user`.

Status: these prerequisites are documented, not exercised by a deploy. No deployed environment was started for this reconciliation.
