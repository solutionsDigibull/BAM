# Builder 10e850 handover — reviewer review queue (2026-12-13)

Owner decisions A1–A8 (2026-12-13) are the authority for direction; **independent review is still required for every RED item below**. All work is local; nothing pushed; no live DB touched.
RED candidates live on isolated branches off `integration/local-20261211` (base `4da0b68a`); **none is merged**. Review each branch with `git diff 4da0b68a..<branch>`.

## 0. Baseline facts
* Last full PG security gate on baseline (with item B routine): 900 passed / 0 failed / 0 skipped (the 1 non-pass of "901 selected" is the allow-listed bare-cluster skip).
* Non-PG triage vs clean HEAD (10 parallel groups): **no regressions**. The only failures are the pre-existing ones verified on a clean HEAD earlier (`test_project_workspace::e4_1`, `test_adr_coverage` x2, `test_check_standards`, `test_engineering_metadata` x2) and the 9 `test_invitation_accept_platform_postgres` tests that error only without a PG DSN.

## 1. RED candidates (branch, what, why it is RED, evidence)
| # | branch | commit | RED because | evidence |
|---|---|---|---|---|
| A6 | `candidate/a6-lineage` | see `git log` (5 commits) | new tables + 3 new SECURITY DEFINER routines + EXECUTE grants + changes to `job_run_capture_v1` / `apply_job_operation_v1` | `tests/unit/test_job_lineage_postgres.py` lin01-06, `test_pipeline_state_fenced_postgres.py` ps01-05, pip08; job/authority/scope-lineage suites; full PG gate run on the branch: see section 4 |
| item B | `candidate/itemb-eligibility` | c06f4d01 | new grant (owner UPDATE on invitations lifecycle cols) + eligibility predicate on both paths + invite-row creation (SF-13 path) | mirror08, rbac `test_itemb_*`, login-gate t02b, 1136 |
| SF-F4 | `candidate/sf4-filetype-platform-read` | e182d375 | 2 new SECURITY DEFINER routines (`filetype_current_v1`, `filetype_quarantine_v1`) + EXECUTE to the operator-session login | PG fa06-08, API `test_sff4_*`; doc `sf-f4-filetype-platform-read-candidate.md` |
| A3 | `candidate/a3-routing-required` | a9d992d1 | boot-time security setting (refuse `DB_ROUTING!=on` when deployed) | `test_routing_required_when_deployed.py`; test_settings fixture sets DB_ROUTING=on |

### A6 design points that deviate from / refine the owner direction (please rule)
1. **No `grant_ref` DTO.** The activity names its own workflow from Temporal (`activity.info()`); the database resolves (workflow, run) through `job_root_v1` to the grant. Unregistered identity => refused. Smaller contract surface, nothing bearer.
2. **Run-id convention.** Grants are keyed by SBAM's server-minted `run_id` (not Temporal's run id) — the parent therefore knows the child's run id before start. The INTENT stores `expected_run_id`; bind accepts only that id. (Closes "do not assume Temporal run id": the evidence is the parent-authorized id; Temporal-side describe can be an extra reconciler.)
3. **Spawn authority** = `job_spawn_policy(parent_scope, child_scope)` seeded for pipeline->{ingest_version, sub_skill_build} and masters_scan->master_document; the ROOT scope is recorded in a ROOT lineage row written by the COMMAND start path (`create_job_root_lineage_v1`).
4. **TransitionRequest.run_id** (optional; missing under routing => refused) is the only DTO change. Workflow edits use `workflow.patched("job-lineage-v1")`.
5. **Not built / needs your decision:** recovery-generation binding (no `recovery_generation` on grants today; see `job-system-grant-proposal.md`), the TENANT_DURABLE system-start routine (A7; proposal only), grants for ingest/sweep roots, Temporal-side reconciler for crash/unknown-outcome (intent persisted pre-start is the anchor; the bind refuses until parent authority + run id match; a sweep that `describe`s the deterministic id is the missing piece).

### Rollout / drain / restart / recovery notes (candidate A6; no deployment authorized)
1. Drain: let in-flight ProjectPipeline / SubSkillBuild runs finish (or cancel) BEFORE deploying new workers: old runs have no grant and no lineage, and under routing their `apply_pipeline_transition` is refused (missing run id) — by design, fail closed.
2. Order: migration (`0114_job_run_lineage`, PROVISIONAL number; central owner assigns) -> `install_job_authority` (installs/replaces the routines; registry drift check must pass) -> deploy API (start path mints grant + root lineage) -> deploy workers -> start NEW runs.
3. Restart of a revoked/expired run never converts it to durable authority: a restart is a new start (new grant) through the human or the system-start path.
4. Rollback: workers back first (they ignore the extra activities only via `patched`), then API; the migration downgrade drops both tables and the unique constraint (refused only if you later add dependants).
5. Recovery fence: NOT yet bound for jobs (see 5 above) — until it is, a restored database resurrects grants within their lease. Decide before production.

## 2. AMBER work already committed on baseline since the last applied delta
* `83949aeb` legacy users-mirror gate (verified mailbox + match; superseded by the item-B candidate which adds the durable-record leg),
* `7d37d678` erasure: a legal-held outbox row is never scrubbed (contract: hold overrides erasure; was a real gap) + test,
* docs: `tenant-job-classification.md`, `backlog-classification-derived-platform-primitive.md` (+ typed caller map JSON), `finance-caller-integration-plan.md`, `users-mirror-login-ddl-proposal.md`.

### writers.json deltas for the integration authority
* `server/api/sbam_api/projects/repository.py::remove` -> exempt ("repository primitive, protected by its joined-command caller; typed caller map").
* Item B writers (`identity/service.py::_insert`, `::_refresh`, `identity/repository.py::update_user_if`): hold until the item-B candidate is reviewed, then restricted_identity ("gated mirror; routed path = bam_auth.mirror_login_v1; PG mirror01-08").
* tenant_job group B/E and the primitives: wait for A6 review (callers of every primitive except `projects/repository.py::remove` are still unmigrated Bar-2 writers).

## 3. Findings you should know
1. **Erasure vs legal hold** (fixed, above).
2. **Platform quarantine**: the importer's malware path wrote a tenant-less audit row through a tenant session (impossible for a tenant-less super-admin) — SF-F4 candidate adds the narrow platform audit routine.
3. **Deployed staging**: A3 makes `SBAM_ENV=staging/production` refuse `DB_ROUTING=off|shadow`. `compose/.env.example` documents it; any VM currently running staging with routing off will not boot until configured (deployment prerequisite doc: `docs/security/deployment-prerequisites-routing.md` on the A3 branch).
4. **Item B**: central admission already refuses non-ACTIVE users before the mirror; the activation defect is reachable only where the mirror runs without central admission (legacy / dev). Candidate closes both.
5. `pg_security_gate.sh` sometimes keeps its lock after pytest exits (kill + recreate the fixture; unchanged).
6. Finance: no concrete `AdmissionGateway`, no finance principal — the 7 writers cannot be wired AMBER; see the plan doc (package A+B, then writer by writer is not viable).

## 4. Pending evidence
* A6 branch (`candidate/a6-lineage`), full PG security-gate file set run against the branch: **913 passed, 0 failed, 1 skipped** (the allow-listed bare-cluster skip), 109 files, 12m51s.
* `candidate/itemb-eligibility`: PG gate file set **902 passed, 0 failed, 1 skipped** (allow-listed). `candidate/sf4-filetype-platform-read`: **904 passed, 0 failed, 1 skipped**. `candidate/a3-routing-required`: settings/boot suites green (77 + 5 + the deployed-env suites); no PG surface.
* Non-PG full run on A6 (9 parallel groups): same 6 pre-existing failures + the 9 no-DSN errors as the baseline; **no regressions**.
* **Fixture hygiene (important for whoever runs the gate next):** the PG fixture's shared database `labcontrol` is migrated by some suites; running a candidate that adds migration 0114 and then another branch on the SAME fixture makes the second fail with "Can't locate revision '0114_job_run_lineage'". Recreate the fixture (`pg_security_fixture.sh down; up`) between branches. The fixture is currently freshly recreated.

## UPDATE 2026-12-13 (afternoon) — branch heads for the 14:30/15:30 IST review windows
| branch | head | kind | state |
|---|---|---|---|
| `candidate/tenant-job-b-build-certify` | 1ec5bef1 | AMBER | gate 933 sel / 932 pass / 0 fail / 1 allow-listed skip (bare-cluster); 53 deltas in `docs/security/tenant-job-b-build-certify-deltas.json`; FF pending reviewer |
| `candidate/ui-status-endpoints` | a8f63be1 | AMBER (+ test/ADR fixes) | status endpoints, SQLite-regression fix, duplicate-ADR-0055 renumber (0060), stale e4_1 assertion, routing_stack CANDIDATE_REF mode; tests/security 2457 pass |
| `candidate/smtp-health` | efa071d3 | RED | `smtp_health_v1`; PG fa09-10; design `docs/security/smtp-health-candidate.md` |
| `candidate/system-start-ingest` | 48b46ff1 | AMBER (stacked on tenant-job-b) | ingest start mints ingest_version system grant (logical-start-intent run id); scan + type_detection under run_fenced; PG ing16 |
Migration reservations: 0116 finance foundation, 0117 reconciler `ABANDONED` (nothing built yet). Only head today: 0115.
Known gaps (stated): other ingest activities (parsing, relevance, attachments, master_documents) not yet fenced; child ingest started by masters_scan/pipeline workflows has no system grant yet (fenced activities would refuse it under routing: roll these out together); purge_document under PURGE_DELETED stays gated pending the general legal-hold authority (A5); reconciler, finance DDL, general legal-hold design not started.
