# FEATURE-STATUS (canonical, four-axis, computed from feature-index.yaml)

Generated: 2026-12-11T08:48Z  tip: d61448e9ab140825c3fac3cd3fb87b582f4cdda7

## Progress (58 features)

Roll-up status: COMPLETE=7, PARTIAL=37, NOT_STARTED=14
- implementation: done=11, partial=33, not_started=14
- testing: pg=33, none=3, unit=22
- independent_review: none=45, reviewed=13
- runtime_acceptance: pg_db=22, http_live=6, pending=7, none=22, stale=1

## By group (roll-up status)
- 1-database: COMPLETE=3, PARTIAL=3
- 2-authentication: PARTIAL=7, NOT_STARTED=1, COMPLETE=1
- 3-account-management: PARTIAL=6, NOT_STARTED=4
- 4-database-writers: PARTIAL=3, COMPLETE=3
- 5-data-privacy: PARTIAL=6, NOT_STARTED=1
- 6-finance: NOT_STARTED=4, PARTIAL=5
- 7-lifecycle: NOT_STARTED=3, PARTIAL=4
- 8-final-integration: NOT_STARTED=1, PARTIAL=3

## Writer coverage
- discovered 435 (applicable 332); by writers.json status {'exempt': 98, 'unmigrated': 275, 'joined': 57, 'restricted_identity': 5}. NOTE: 'joined'=57 is UNDERCOUNTED — ~15 writer groups migrated this cycle are not yet reflected per-function (builder to update per commit + catch-up).

## Blocker classification (genuine external vs pending-verification vs unfinished)
- GENUINE EXTERNAL BLOCKERS: none. (Prior "independent_review BLOCKED" cleared: C2/C3/acr/drift resolved.)
- PENDING VERIFICATION (built+reviewed, awaiting independent runtime proof): auth browser leg (keycloak_authjs_bff, mandatory_mfa, logout*, multi_tenant/workspace browser cookie leg), mandatory_security_gates (independent + GitHub CI). Throttle = Haiku (tester) session unresponsive.
- UNFINISHED IMPLEMENTATION: Group 3 (invitations_accept, approvals, activation, password_mfa_recovery, refresh), most of Group 5 (exports, derived-data closure), Group 6 (finance/admission/reservations/quotas/accounting), Group 7 (audit_pii, erasure, legal_holds, recovery capture/restore), Group 8 (routing-ON browser acceptance, 10k-tenant perf, consolidation).
