# Go-live readiness checklist (E16.6-T05)

Issue E16.6 (#145). Maps every item of the release gate (`docs/plan/06-mvp-dod-delivery-release.md`, PLAN §28) and the Phase 16 exit criteria to **evidence that exists in the repository today** or to an explicit **`open: needs <prerequisite>`**. Nothing here is a claim that a drill, a UAT or a go-live happened. Evidence status was read on 2026-11-24; re-check the linked issues before relying on a row.

**Rule:** the release is not ready while any row is `open`, or while a critical or high security finding is open (`docs/security/findings-register.md`: SF-05, High, is `open` at the time of writing). Production promotion itself is #148 and is not part of this checklist.

## A. Release gate (PLAN §28)

| # | Item | Evidence or open entry |
|---|---|---|
| A1 | Frozen contracts (ISATVON v1, manifests v1) | Evidence: Pydantic contracts in `server/contracts`; the drift check `make contracts-check` (`python -m sbam_contracts.gen --check`) runs in CI (`.github/workflows/contracts.yml`); manifest hashing issue #20 is closed. Open: nobody has signed that the contracts are frozen for v1: needs the owner's (D3) statement in the release record |
| A2 | Phases 0 to 16 complete | Open: needs epic #17 (Phase 16) and the other phase epics closed; #136 (E15.2) and #138 (E15.4) are still open |
| A3 | Security: tenant isolation, ClamAV, injection defences, immutability, image scans | Evidence: suites in `server/tests/security` (IDOR matrix, tokens, injection, tamper, egress, scans; issue #137 closed); `.github/workflows/rbac-idor.yml`, `sast.yml`; register `docs/security/findings-register.md`. Open: SF-05 High (base-image CVEs) is `open`: needs a rebuild on a newer base image or a recorded formal acceptance before release |
| A4 | Testing: E01 to E20 green x5 | Evidence: scenarios E11 to E20 and the Staging scenario landed in PR #1018 (`client/e2e/stack-build/*.spec.ts`). Open: needs a build-capable stack with a real model and a certifying CubeSandbox host, five consecutive green runs (#136) |
| A5 | LLM golden sets and regression gate | Evidence: issue #139 closed |
| A6 | Temporal replay | Evidence: `.github/workflows/replay.yml`, histories in `server/tests/temporal/histories` |
| A7 | Performance targets | Evidence (not release evidence): `docs/perf/2026-11-23-laptop.md` (T01 failed, T02 passed, T03/T04 not run). Open: needs the prod-like deploy VM with the release digests, the `obs` profile and a Grafana snapshot per run, and a real model and sandbox host for T03/T04 (#138) |
| A8 | Reproducibility: every frozen manifest re-verifies | Evidence: `python -m sbam_api.artifacts.verify` (run inside `sbam-api` by the restore drill); alerts `sbam-frozen-hash-mismatch` and `sbam-frozen-hash-verify-stale` in `compose/grafana/provisioning/alerting/rules.yaml`. Open: needs a run against staging or production data with the report stored |
| A9 | Observability: OTEL, Langfuse, PostHog, in-app alerts | Evidence: dashboards in `compose/grafana/dashboards`, alerts in `compose/grafana/provisioning/alerting/rules.yaml`, issues #140 and #141 closed; in-app notices `GET /notifications`. Open: needs a check on staging that data arrives (alert `sbam-telemetry-missing` silent) |
| A10 | Backup and recovery: restore drill passed | Evidence: `scripts/backup.sh`, `scripts/backup-prune.sh`, `scripts/restore-drill.sh`, runbooks `backup-restore.md`, `restore-drill.md`; issue #144 closed. Open: needs a dated drill report (`/var/lib/sbam-drill/drill-<time>.json` with `PASS`, RPO at most 24 h, RTO at most 8 h, frozen artifacts verified) on a clean VM with access to the backup host |
| A11 | UAT: Admin and FDE sign-off | Evidence: scripts `docs/uat/admin-uat.md`, `docs/uat/fde-uat.md`. Open: needs a real staging run by named people, results with defects linked, no open critical or high defect, and the sign-off record (names, dates, release id, digests) |

## B. Phase 16 exit criteria and the E16.6 safety checks

| # | Item | Evidence or open entry |
|---|---|---|
| B1 | Restore drill within RPO 24 h and RTO 8 h; all frozen manifests re-verify | Same as A10. Open: needs a drill report |
| B2 | Rollback drill passed | Evidence: `scripts/deploy.sh` and `deploy.md` ("Rollback drill (E16.4-T03)"). Open: needs staging, one drill run, `log.jsonl` line `rolled_back` and the alert, recorded in the release PR |
| B3 | Runbook: stuck Temporal workflow | Evidence: `docs/runbooks/temporal-stuck-workflow.md`. Open: needs a staging drill (stop `worker-build`, alert, recover) |
| B4 | Runbook: CubeSandbox host down | Evidence: `docs/runbooks/sandbox-host.md`, alert `sbam-sandbox-host-down`. Open: needs a certifying host and the E16.6-T03 drill (stop the host, alert in under 5 minutes, runbook restores, `TESTING_BLOCKED` Sub-Skills resume via Retry); #122 and #762 are open |
| B5 | Runbook: OpenRouter outage | Evidence: `docs/runbooks/openrouter-outage.md`. Open: needs staging on the real profile and model money for a drill |
| B6 | Runbook: ClamAV failure | Evidence: `docs/runbooks/clamav-failure.md`, alert `sbam-clamav-signatures-stale`. Open: needs a staging drill (block updates, `SCAN_FAILED`, recover, Retry) and a check of the restart behaviour noted in the runbook |
| B7 | Runbook: disk full | Evidence: `docs/runbooks/disk-full.md`, alert `sbam-disk-usage`. Open: needs staging and the E16.6-T04 drill (fill to 95%, writes 503, expand, recover) and the disk-expansion step the runbook leaves blank |
| B8 | Runbooks for restore and rollback | Evidence: `backup-restore.md`, `restore-drill.md`, `deploy.md` |
| B9 | Runbook for Staging mode and Commit | Evidence: `docs/runbooks/staging-runtime.md` (Commit order, symptoms and fixes) and `workflow-registry.md`; `scripts/staging-proof.sh` is the mock-only proof. Open: needs a run on a deployed staging VM, which `staging-runtime.md` lists under "Not covered" |
| B10 | Runbooks tested by drill, not just written | Open: needs people and a real staging for each drill above; no drill has been run for the runbooks added by this checklist |
| B11 | Sign-off blocked while any critical or high defect is open | Evidence: the rule is in both UAT scripts. Open: needs the UAT run and a defect list |
| B12 | UAT on staging uses non-sensitive data only | Evidence: the rule is in both UAT scripts. Open: needs it to be confirmed at the run |
| B13 | Readiness requires the restore drill and the rollback drill | This checklist: A10 and B2 must not be open |
| B14 | First real Workflow certified, frozen and exported or committed in production | Open: needs production, a real model, a certifying host and #148 (promotion); hashes verify afterwards (A8) |

## C. Prerequisites that block most open rows

| Prerequisite | Rows it blocks |
|---|---|
| A real staging environment with the release digests and the `obs` profile | A7 to A11, B2 to B7, B9 |
| A real model (OpenRouter key and budget) | A4, A7, B5, B14 |
| A certifying CubeSandbox host (KVM): #122, #762 | A4, A7, B4, B14 |
| Named people: Admin and FDE signers, a platform operator for drills | A11, B3 to B7, B10 |
| Base-image rebuild or a recorded formal acceptance of SF-05 | A3 |

## D. Release record

Fill when the rows above are closed: release id and image digests, each row's evidence link (a PR, a drill report or a dated record), the Admin and FDE signers and dates (with a delegate if one was needed), and the open-defect count (must be 0 critical and 0 high). Keep it in the release PR or `docs/uat/records/`.
