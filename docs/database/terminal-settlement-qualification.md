# Current-base terminal settlement qualification

Local branch `codex/terminal-settlement-qualification-local`, based on exact integrated
`5c6c72ef190e66ccccdf049446063bd9d852e3df`. The earlier DB branch is preserved. This leaf
changes only this document and NEW `tests/unit/test_terminal_finance_settlement_postgres.py`.
It does not re-parent the migration again or edit shared auth, workers, roles or the register.
Claude retains the carried-forward0096/0099 integration and runtime qualification ownership.

## Evidence and prepared cases

The new fixture uses actual current-head migrations, real financial admission/claim and
expense repositories, actual0095 invocation/attempt lifecycle events, retained audit,
current verifier enrollment and the private resolution entry. Provider verification remains
explicitly SYNTHETIC; no credential, real provider, customer data or server is accessed.

Ten prepared PostgreSQL cases:

1. Explicit VERIFIED_ZERO produces one RESOLVED claim, held decrement, audit and outbox;
   exact replay never repeats the decrement or the event.
2. Receipt/census without applying the financial effect cannot commit.
3. Caller root rollback removes resolution/audit/outbox while preserving the prior claim.
4. Omitting an unresolved sibling from a fresh target proof refuses release.
5. A NULL validation-phase argument cannot skip guarded validation.
6. Positive actual expense, credit and above-cap cost retain their exact values (three cases).
7. A proof expiring in real server time refuses and preserves the claim/hold.
8. A later correction settles its latest target; original and corrected targets are not summed.

All ten are collected and static-checked; execution is pending an owned runtime slot.
Do not infer PASS from collection, a synthetic verifier or existing structural migration tests.
The existing current-base pure model/migration/port/adapter/exposure/ledger suite separately
passed161 tests5.87s; these counts exclude the ten unexecuted PG cases. Ruff/Black/strict
mypy pass on the new test. Full `make check` is NOT RUN. No production activation is implied.

The earlier DB-owned structural run at exact6cbe19ff passed7actualPG13.53s on its original
0095 parent. Its first run failed on double-applied check names and was corrected before
attempt02; both logs/cleanup manifests are retained under the DBA artifact root at
`local-work/terminal-finance-pg-evidence`. Claude independently carried/re-parented and
qualified the migration on the newer chain; use that owner's evidence for the newer graph,
not the old7-case source hash. Do not add overlapping counts together.

Current leaf evidence: `local-work/terminal-settlement-current-base-evidence` under the DBA
artifact directory contains exact-base static-suite XML/logs. The runtime slot request was
sent to the current owner; no second fixture was launched while its PG/Keycloak containers
were active. Do not borrow their socket or dispose of their services.

## Exact slice-E interface and readiness

`sbam_workers.llm.admission_adapter.AdmissionGateway[T]` is a PROTOCOL. No production
implementation exists in this base. `WorkerAdmissionAdapter[T].execute(DispatchRequest,
send_bifrost)` is the concrete coordinator, but injecting an in-memory gateway is not
production readiness. Its asynchronous operations are:

- `prepare(request) -> Preparation[T]`: bind the original invocation/backend/generation;
  a retained result replay must be authorized now, not solely when it was first generated.
- `admit(request) -> AdmissionReceipt`: COMMITTED only after complete bound, current caps,
  financial and scoped quota holds, current authority, audit/outbox commit on one root.
- `claim(request, admission) -> ClaimReceipt`: only this commit's fresh winner returns WON
  with exact reservation UUID, original claim and bounded server-clock interval. REPLAY or
  UNKNOWN never authorizes a second send. No request/claim receipt accepts mutable rebinding.
- `publish(request, claim, completion) -> PublicationReceipt`: new joined current-authority
  check and atomic business/evidence publication. Denial must still preserve incurred usage.
- `uncertain(request, claim, fixed_reason)`: durable idempotent uncertainty recording; never
  release/refund by lease expiry, finally cleanup or an old generation fallback.

The worker receives no raw SQL Session, admin credential or generic COMMAND authority.
A deployment-owned authenticated client must reach purpose-specific trusted server entries;
those entries own the verified root and phased C0/R0 -> R1 account/mode/budget -> R2 tenant /
R3 project -> current job grants -> source/claim/domain/audit locks. Broker/credential I/O
and provider verification occur outside SQL locks. A prior ALLOW/cookie or model constructor
cannot replace current authorization. Existing customer prepare ports immediately acquire
R2+ and cannot be wrapped around a later R1 finance call.

Three concrete dependencies are still absent, so slice E is NOT READY to enable:

- Auth-owned purpose-specific retained-job/service C0/R0 entry and current global-stop,
  retained grant/run/source/revocation/fence assertions. Do not fabricate a human issuer/
  family for a worker. Existing `bam_auth_owner` does NOT authenticate settlement-service
  eligibility and receives NO finance EXECUTE grant (auth disposition40506).
- Database gateway/repository performing same-root current scoped quota admission and
  unique backend/attempt arbitration. Current pure receipt values are not that implementation.
- Real operator-enrolled provider evidence/bound/finality adapter, custody and private
  financial execution role. The INVOKER owner-only terminal prototype has ZERO runtime
  execution grantees; not even a tenant COMMAND login may call it. A NOLOGIN owner name
  alone does not establish an authenticated caller boundary.

No worker client fallback or new attempt should be added to disguise a missing dependency.
Claude owns existing workers/llm caller edits once these concrete ports are integrated and
reviewed. The DB task owns this qualification and subsequent private finance integration;
auth owns the purpose-specific outer authority. Remaining hosted recovery/scale/provider
acceptance and live changes stay separately gated/local-only.

## Auth-owner current interface disposition

Auth-owner handoff41482 explicitly confirms settlement/job C0-R0 is NOT IMPLEMENTED:
there is no production outer signature, owner/caller allowlist or trusted service evidence
validator to consume. The current `bam_auth.assert_credential_v1`, `lock_identity_v1` and
`admit_session_v1` bind HUMAN COMMAND and exact issuer/subject/family. They MUST NOT be
reused by a JOB/settlement component or supplied a fabricated originating family. Likewise,
`prepare_customer_session` goes R0 directly to R2+ and cannot be a finance R1 prelude.
No new finance EXECUTE grant to `bam_auth_owner` is permitted by this disposition.

The future outer service boundary must pin the component credential's purpose, current
global-stop/enrollment eligibility, retained job/run/source/claim and complete evidence
census on the SAME root before R1. Its names/signatures are not frozen. Database code must
not invent that shared contract or call the protocol/fake gateway a production adapter.
The positive inner-finance fixture remains independently useful and explicitly synthetic;
it supplies no current actor/job authority, provider-finality verifier or activation proof.

## Independent runtime selector

The positive suite uses its OWN `BAM_TERMINAL_TEST_DSN`, control database
`terminal_control`, marker `bam.terminal_fixture=owned-9adc59` and socket selector
`/tmp/bam-terminal-9adc59-socket`. It rejects any other username/database/host/query/marker.
It does not use the historical inbox alias that Claude currently points at its own fixture.
Its template is a fresh canonical-head database, cloned per case; only UUID-named owned
case/template databases are dropped. The external DBA runner uses its own labelled
`bam-terminal-9adc59-owned` container. Neither shared socket alias nor peer services are
removed or adopted. Envelope and explicit peer runtime release remain mandatory.

## Actual positive qualification and correction

The10 positive/negative settlement cases executed on owned PostgreSQL16.15 and passed
13.66s with zero failures/errors/skips at final attempt03. The current-base existing pure
suite separately passed161 cases5.33s. These counts are separate and not added to earlier
runs. Exact source hashes, full errors/XML/resources/startup/cleanup are retained under
`local-work/terminal-settlement-pg-evidence` in the DBA artifact directory, final summary
`FINAL.json`. The authorized overlap was with Claude's exact75a9 container; its services
and inbox/q socket paths were untouched. The owned container, volume, private socket,
short selector and child process are gone. This is synthetic inner-finance acceptance only.

The first positive execution found a REAL shared-trigger defect: combining the outbox
relation test with `NEW.conflict_id` in one SQL expression accessed that nonexistent field
when inserting a resolution-attempt row. The minimal fix selects the relation first, then
checks the outbox field inside its own nested IF. The runtime SQL provider and frozen0096
body have the same correction; no parent, schema shape, privilege or role changes. The
positive case fails before the fix and passes after it. Initial complete failure logs remain.

Attempt02 then passed the positive case and reached an intended commit refusal, whose test
incorrectly expected SQLAlchemy InternalError rather than its actual ProgrammingError/
DBAPIError mapping. The tests now expect DBAPIError with exact refusal messages where
applicable; no guard was weakened. Attempt03 passed all10, including explicit-zero replay,
whole-root rollback, omitted unresolved siblings, NULL validation phase, actual expense,
credit, over-cap cost, real-time expiry and latest correction without double counting.

This does NOT supply production admission/service/job authority, real provider finality or
finance runtime roles. No worker caller is enabled, no runtime EXECUTE grant is added, no
live DDL or remote action occurred. Full make check, actual provider/custody/hosted recovery,
all-writer lock closure and purpose-specific outer boundary remain open requirements.

## Combined same-source regression queue

A follow-up parametrized wrapper reuses the seven existing structural migration/ACL case
bodies against this leaf's independent terminal fixture, alongside the ten positive cases.
Its template starts at0092; each positive case upgrades to current head, while structural
cases perform their own exact upgrade/downgrade sequences. This avoids borrowing Claude's
inbox socket or duplicating the structural test logic. Seventeen cases are collected and
static-checked, NOT yet credited as a combined PG run. The initial follow-up launch was
refused before any container/DDL because a newly observed peer `bam-ws-recheck` container
was outside the prior overlap allowlist; owner handoff is pending. A prelaunch cwd mistake
was corrected before the test edit; no service was changed. The earlier10-case actual
PASS remains pinned to attempt03/source3b5fcb04 and is not replaced by collection alone.

## Combined qualification completed

After explicit peer release41517, the SAME frozen candidate at
`b7ea70125b9cccc468ab69e9772ac3236b4d40fe` executed all17 PostgreSQL cases and passed35.87s
with zero skips/errors/failures. This supersedes the combined-run pending status above;
the previous10-case proof and failure logs remain historical, not additive totals.
The seven reused structural cases and ten positive cases now share the corrected SQL,
current0099-parent migration chain and independently owned fixture. Exact committed-source
hashes match the tested files. No further code change was needed after this combined run.

Evidence: DBA artifact `local-work/terminal-settlement-pg-evidence/attempt04` plus
`COMBINED-FINAL.json` records XML, full logs, resource samples, launch and cleanup. Actual
minimum available memory3787.8359375MiB, zero samples below3072MiB. The isolated container
used384MiB memory=memoryswap,1CPU and networknone; container/fullID, volume, private socket,
short selector and child process were verified removed. Peer paths stayed untouched.
Runtime slot release was sent41519. This is not sustained capacity or real provider proof.

The SQL integrity/settlement milestone is now locally qualified within this17-case scope.
Production gateway, purpose-specific service/job C0-R0, financial role/enrollment/trusted
provider evidence implementation, full make check and hosted recovery/activation remain
open. No tenant EXECUTE grant or enabled caller was introduced by this qualification.
