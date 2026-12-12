# Deployment prerequisite: per-tenant database routing is mandatory (A3, owner decision 2026-12-13)

`Settings` refuses to load when `SBAM_ENV` is deployed (anything outside development/test/ci) and `DB_ROUTING` is not `on`
(`off` is the legacy shared-engine path; `shadow` still serves requests from it). There is no override flag.

Before the first deployed start you need: the provisioning of the fixed LOGIN principals and RLS barriers
(`scripts/e2e/provision_routing.py` is the rehearsal recipe), `DB_ROUTING_CONFIG` (0600 JSON), `SESSION_ENFORCEMENT=on`,
`WORKSPACE_CONTEXT_KEY`, the operator / workspace / invitation-accept LOGIN configs, and Temporal workers on the JOB principals.
Dev and CI keep `DB_ROUTING=off` as a development-only compatibility mode; the legacy users-mirror and first-sight row creation
are reachable only there. Tests: `tests/unit/test_routing_required_when_deployed.py`.
