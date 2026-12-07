# Test-server integration snapshot - 2026-12-07

Published branch: `codex/test-server-integration-20261207` in `solutionsDigibull/BAM`.
This is a test candidate, not production security acceptance or an instruction to deploy
against an existing database. No deployment, live database change, service restart or
remote merge was performed during publication.

## Included source

- Complete Claude integration checkpoint `8949e23603a954d7e28bd2352069e012d7818626`:
  tenant LOGIN routing/pools and RLS tooling, platform-job routing, session enforcement,
  unified login, workspace selection/invitations, object access/lineage, disabled finance
  and admission foundations, realm claim repairs, tests and implementation register.
- Auth read-admission `105fb0e5b26e2dbd8068d56fbd71e674a05cfe48`, selected as
  `5c572b88`: SQL read admission and same-root wrapper, disabled/uninstalled/unwired.
- Hosting activation checkpoint `63fe90a50a59cf162fc22fc549bc4b6797ced55b`, selected
  without unrelated branch history: owned activation, isolation verification and sticky
  first-fault reconciliation. No systemd unit was installed/enabled and no real activation
  was performed.

The local worktrees, untracked runtime configuration, local evidence, database files,
credentials and dependency directories are not repository deliverables. Earlier private
DB/accounting prototype branches are preserved separately rather than copied wholesale.
The historical implementation register contains earlier checkpoints and restrictions;
this publication is authorized by the user's explicit request to push for test hosting.
It does not change the documented activation gates or mark every register item complete.

## Current behavior and gaps

The transitional `user_sessions` enforcement remains the runtime session authority. The
approved central issuer/principal/family/admission/lease authority and its new SQL routines
are not completely wired. Do not retire the transitional path, enable both authorities,
or grant raw critical DML to make the new ORM adapters work. Operator/reset authorization,
joined SQL mutation coverage and all-writer migration remain incomplete.

The new SQL read stage is for EVALUATE/BACKGROUND reads only. It never enrolls an unknown
lease, touches activity or authorizes later mutations. It requires trusted proof ingress,
the actual pooled credential receipt, current recovery permit and exact same transaction.
See [the interface and qualification limits](../security/sql-read-admission.md).

Finance source/schema/inner settlement tests do not establish the missing production
job/service C0-R0 gateway, real provider evidence finality or runtime grants. Hosted
cold boot, OpenBao delivery/rotation, recovery custody/fencing, restore and full target
security acceptance remain open. Fresh auth_time is recency, not MFA assurance.

The candidate has one Alembic head: `0100_membership_invitations`. This is code graph
verification only, not proof that any server database has been upgraded or can safely
adopt the chain. No database purge or migration of existing customer data is authorized
by this snapshot. Use an isolated test database and evaluate its exact prior revision.

## Checkout and test-host setup

```bash
git clone --branch codex/test-server-integration-20261207 --single-branch \
  https://github.com/solutionsDigibull/BAM.git BAM-test
cd BAM-test
```

Follow [the Docker setup in the developer guide](../DEVELOPER_GUIDE.md)
and the appropriate existing deployment runbooks for the chosen host/environment.
The local Compose path starts from `compose/.env.example`; fill its required environment
settings using the host's approved secret delivery mechanism. Keep actual environment
files and credentials outside Git. Configure the correct public portal/Keycloak origins;
localhost defaults do not describe a remotely accessed test server. Stage/prod render and
validation requirements remain in the deployment runbooks. Do not use placeholder keys
or quietly disable security checks to make a deployed configuration start.

The full core stack's existing documented Docker memory prerequisite is at least12GB;
the small isolated PostgreSQL fixtures used for unit qualification are not a complete
stack capacity measurement. This publication performs no host placement or resource
allocation. The separate [host activation runbook](host-activation.md) records the
unaccepted cold-boot/rotation/recovery gates; its new controller is not automatic setup.

## Validation provenance

- Earlier full server run at `01844fef`:14,098 passed,1,152 skipped,1 expected failure.
  This is historical evidence, not a rerun of this exact publication candidate.
- Auth read-admission author fixture:25 PostgreSQL cases passed, with synthetic verified
  ingress and minimal parents; production pooling/RLS/HTTP is outside that proof.
- Hosting checkpoint author evidence:467 focused cases passed; no root cold-boot claim.
- Publication runs lint, formatting, typing, tests, contracts and the single-head checks
  against the combined candidate. The precise terminal result is recorded separately in
  the publication handoff; a check not completed is never credited as passed.
- Current tracked-snapshot secret scan passes. The added-history scan flags only two
  deliberately public invitation-test fixtures in an earlier commit; they are not
  issued credentials. Their current source uses an obviously synthetic fixture value.

### Publication terminal checks

Lint/formatting, backend mypy (1,609 files), client typing, contract drift (227 generated
files), the single-head check, all1,297 client tests and the production Next.js build pass.
ESLint reports76 warnings and zero errors. The tracked-source secret scan finds no secrets.

The monolithic backend run was interrupted for host memory pressure below1GiB available
after13,393 passes,342 skips,1 expected failure and1 stale test assertion. The assertion
expected finance0096 to remain the head after the legitimate0100 successor; it is corrected
to assert a single head and0096 ancestry while preserving its frozen parent and shape
checks. The corrected file plus the interrupted/remaining unit-test tail passed separately:
1,118 passed,20 skipped. These counts overlap; do not add them or claim a fresh monolithic
`make check` pass. All files before the interrupted upload-cleanup file completed, and that
whole file is included in the final tail batch. PostgreSQL/hosted fixtures without their
explicit owned DSNs remain skipped and are not credited as runtime acceptance.

An initial client test run inherited NODE_ENV=production and failed on unavailable React
test APIs; the correctly configured NODE_ENV=test run passed. An initial production build
used an external node_modules symlink rejected by Turbopack; a frozen offline install
inside this worktree fixed the setup, and the final production build passed. No dependency
or lockfile source change was needed. The memory-stop and setup-failure logs are retained
locally; neither a code failure nor an unrun check is reported as passing.
