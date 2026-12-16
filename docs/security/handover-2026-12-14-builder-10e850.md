# Builder handover 2026-12-14 (10e850 -> builder-01 / b9c2ce)

Owner: Manish (Imbo account 11270840). Sessions: tester 262a6c (`11270840/262a6c`), fn-testing 360741 (`11270840/360741`), integration/security reviewer a37f03 and reviewer 518a07 (NOT in the Imbo contact list: no route; ask the owner), Codex is out of credits (its work lives on `frontend/reconcile-473416`).

## Rules (owner decisions, do not relax)
- Local only: no pushes, live migrations, server changes, extra paid agents, extra spending without owner approval.
- RED items (new routine/grant/RLS/authority boundary, finance 0116): review packet first, isolated branch, never self-approve, independent acceptance mandatory. AMBER under approved patterns: chain without waiting.
- Reuse first: upgrade BAM, never a parallel stack. Keep `routing_stack.sh` only for focused authority tests. Preserve ADR 0046 relevance degradation. No assurance relaxation (MFA all, acr 2), no fake projects, no legacy fallback when deployed, DB_ROUTING=on and JOINED_COMMANDS=required enforced when SBAM_ENV is staging/production.
- `docs/implementation/writers.json`: never hand-edit; `git checkout` it after `--check`. Use `TMPDIR=/home/Fool/tmp-builder`. PG fixture: `scripts/ci/pg_security_fixture.sh down|up /tmp/bam-pg-security`, `. /tmp/bam-pg-security/env`, remove /tmp/bam-pg-security.lock if a dead gate holds it. Tests: `PYTHONPATH="api:contracts:workers:tests:tests/unit:tests/api"` from `server/`.
- Delegate verification/log reading to the tester; builder implements and commits.

## Baseline state (`integration/local-20261211`, check `git log`)
Landed: migration ids restored to upstream (0107_code_attempt_manifest_fk; 0108..0113 local; head 0115; test_migration_history_compat + docs/security/migration-compatibility.md); 8 upstream fixes (#1529,1531-1537); ingest Bar-2 fencing (candidate/system-start-ingest merged, PG gate 936/937); Codex client/BFF work (167 files, incl. app-lease fix 9865d3f7; server/ops/hosting/RED commits NOT in baseline); JOINED_COMMANDS required when deployed; compose routing overlay `compose/compose.routing.yaml` (`make up PROFILES=routing`: routing-volume-init, keycloak-harden (harden_realm.py --mfa all, one authoritative realm hardener), routing-init (scripts/routing/routing_init.py + scripts/e2e/provision_routing.py --in-place), routed env for api/workers/web); preflight.sh wired into make/CI/local acceptance; login fixes (blank /login: Referrer-Policy same-origin + allowedDevOrigins; canonical-origin redirect 127.0.0.1->localhost); llm lineage no DELETE for new derivative; routed SOW approval relay skips loudly.
Verified live by tester on compose routing stack: E01 (with symmetric portal-isolation assertions), E02, E04, E05, E06, E07, E09 pass; onboarding/approval/second-tenant membership pass; real-browser sign-in with TOTP passes from localhost and 127.0.0.1.

## Open branches (all local, nothing pushed)
- `hosting/staging-readiness` @ 43a3834c: baseline + merge of Codex candidates (deployment, SMTP, provisioning, recovery incl. RED 64b188e7) + fork `fix/restore-drill-authoritative`. 6 deploy-lint tests fail (R8: RECOVERY_IDENTITY_FILE "not granted to this service" in compose.deploy.yaml; cause unfound; Codex's own branch fails the same 5 in test_e16_3_deploy). worktree .workspace/wt/host.
- `candidate/masters-scan-tenant-run` @ 5274c664 (RED, isolated): migration 0118 `temporal_runs.project_id` nullable + CHECK type='MastersScanImport'; sentinel UUID(0) mapped to NULL at DB boundary. Packet: docs/security/temporal-runs-tenant-scope-ddl-proposal.md, patches in .workspace/evidence/masters-scan-red-review/. Its own PG gate was started, result unread (log /home/Fool/tmp-builder/ms-gate.log). E03 live verification pending (tester offered; needs disk).
- `frontend/reconcile-473416` (Codex, worktree .claude/worktrees/frontend-473416): remaining candidates SMTP status, provisioner, recovery publisher/permits, deployment.
- Fork branches not yet reviewed: fork/claude/central-authority-impl (25), cubesandbox-local-host (22), infra/shared-infra-portability (45); skipped: codex/auth-browser-security ec31f910 (DOMPurify; conflicts with client lockfile).
- Upstream origin/dev unchanged at 1d130f9e (fetched once today).

## Owner decisions pending (ask, do not assume)
1. Staging authority delivery: compose.deploy.yaml references routing_config/workspace_config/operator_config/recovery_identity not declared in secrets and not checked by check-secrets.sh; Codex's OpenBao controller path is "not accepted". My recommendation: staging-only file delivery via provision_authority.py + declare + check-secrets, reviewer approval required.
2. Issue #3 (inline login): recommend keep Keycloak hosted screen (themed); inline ROPC would drop acr 2. Issue #1: render workspace picker on the callback landing; pre-auth tenant listing leaks accounts/tenants.
3. Reviewer route for RED packets (masters-scan, authority delivery, finance 0116).

## Work still to do (priority order)
1. Hosting gates (deployed mode, same compose, SBAM_ENV=staging, no dev seeds/bypass): fix R8 lint failures on hosting/staging-readiness; staging secrets/TLS (compose/postgres/gen-tls.sh), Caddy TLS, rendered realm, Mailpit overlay (local only), images by digest; explicitly disable unavailable features (Bifrost/CubeSandbox/OCR/build/export) at API and UI, fail closed. Then prepare the consolidated integration branch for manishp-wk/BAM: show commit, changes, evidence, deploy plan BEFORE asking push approval; define pinned-release/upstream adoption process (existing deploy.yml/deploy.sh).
2. E10 (SOW) still failing: relay skipped under routing; need routed per-tenant sweep (derived_sweep) or verify approve path. E03 verify with masters candidate. Token-budget alert `notify_project` as JOB reads project_members (wrong principal): needs a notification intent kind + PRIVATE relay (see core/private_relay.py, notifications/intent.py KINDS).
3. Remaining Bar-2: pipeline/masters_scan child-workflow grants, sow/isatvon/commit/staging fencing; Temporal reconciler detection (0117 ABANDONED = RED); finance 0116 RED packet (docs/security/finance-authority-contract.md); derived_publication, platform_maintenance, customer_command/privileged_admin writers (158 unmigrated); erasure/legal-hold/recovery; purge stays inactive.
4. Fix/stabilise: flaky tests/temporal/test_build_scheduler t06; 9 PG-only errors in test_invitation_accept_platform_postgres need own DSN; stack-build E11-E20 need Bifrost/CubeSandbox (compose.sandbox-cube.yaml) not in routing profile.
5. Tester e2e branch `tester/e2e-routed` (merged to baseline up to b03d618d; E04 locator fix 9a95b692 not yet merged: ask tester for hash).

## Environment notes
Host rebooted 07:54 UTC 2026-12-14; owner stack project `sbam` (web :3100, keycloak :8080) restarted by me at 07:57 with docker start (also started tester's manual rt containers matching ^sbam-: sbam-worker-rt etc.). Tester stack `sbamtest` (web :23000, keycloak :28180) is still DOWN; tester must restart it. fn-testing left a throwaway Keycloak user fn-test-* in realm bullm (cleanup owed). Disk ~116G free on /home; /tmp tmpfs fills.
