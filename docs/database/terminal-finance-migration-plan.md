# FIN-2 B successor SQL plan

LOCAL design-to-build contract after0095 and finance-portsca47b0f7. This document consumes
no DDL. Revision0096 is conditionally reserved by the integration owner; requested exact
revision0096_terminal_finance_resolution ->0095_llm_admission_foundation awaits
formal allocation against this amended plan before DDL;
there is no parallel Alembic head. Preserve0094/0095, expensebdf and all private prototypes.

## Exact new records and changes

1. `financial_verifier_enrollments`: global account-owned authority UUID/generation composite
   key, account RESTRICT FK, nonsecret key version, verifier kind/capabilities, finite
   validity interval, operator audit RESTRICT FK, enrolled-evidence hash and explicit
   terminal retirement. Generation/key identity is immutable; retirement is monotonic and
   audited under the financial account guard. No credential bytes, environment enrollment,
   default verifier or tenant-supplied authority selection. Historical enrollment versions
   remain readable for evidence after retirement; current eligibility is checked anew.
2. `financial_terminal_resolutions`: global finance-owned UUID, UNIQUE(reservation_id),
   exact retained reservation/dispatch/claim/expected-revision binding; operator-enrolled
   authority/generation FK, key version, FINALIZED/VERIFIED_ZERO status, original request
   fingerprint, invocation UUID RESTRICT FK plus complete attempt-census count/digest,
   evidence/complete-reconciliation fingerprint, exact actual total and finite
   verification/expiry/record time. One receipt cannot settle a different or revised claim.
   No UNKNOWN/PARTIAL receipt permits terminal projection. The original terminal fact is
   retained rather than overwritten by retries or later provider corrections.
3. `financial_resolution_effects`: resolution FK plus economic-event UUID composite key,
   exact accepted posting UUID RESTRICT FK/sequence/statement fingerprint and latest target
   amount. UNIQUE(resolution,posting). Each economic identity appears once using the latest
   accepted target; no observation-based second expense or original+correction double sum.
   Account/currency/attribution/original attempt must match the reservation. Bounded complete
   reconciliation refuses more than100 effects, inconsistent receipts or ambiguous coverage.

4. `financial_resolution_conflicts`: immutable global finance UUID, reservation/account
   RESTRICT references, original operation UUID, existing/claimed canonical fingerprints,
   fixed reason and bounded nonsecret claimed-evidence references. UNIQUE(reservation,
   operation,claimed_fingerprint,reason) prevents duplicate quarantine without replacing
   accepted facts. Changed content returns a conflict result so the caller can COMMIT
   quarantine; it must not raise an exception that rolls the conflict back.
5. `financial_resolution_outbox`: immutable global finance UUID with exactly one resolution
   or conflict RESTRICT FK, fixed kind and UNIQUE(source,kind). These are publication facts;
   delivery attempts/claims are separate mutable consumer state. Receipt/conflict plus
   outbox must commit with the effect/refusal. No notification tenant-null workaround.

6. `financial_resolution_attempts`: immutable global-finance evidence; composite PK
   (resolution_id,attempt_id), UNIQUE(resolution_id,ordinal); RESTRICT FKs to resolution,
   retained admission attempt and optional original financial reservation. Stores ordinal,
   attempt revision, request hash, captured reservation revision/claim, explicit closure
   status and reconciliation evidence hash. The SQL guard derives and verifies tenant/
   project/account/invocation through the actual parent rows; caller attribution cannot
   substitute for those joins. Every actual attempt, not only successful observations,
   must appear exactly once. A missing claim/hold may be VERIFIED_UNSENT only with retained
   no-send proof; a claimed retry cannot be relabelled unsent. No UNKNOWN/INCOMPLETE entry
   permits resolution, including on a sibling of the particular target hold.

No new tenant-owned table is proposed: these are privileged global financial records,
whose request/reservation references preserve exact original tenant/project attribution.
They receive deny-first SECURITY_AUTHORITY classification with no tenant wildcard or raw
runtime exposure. Their scope derives through immutable finance/source lineage, not RLS
GUCs or an actor UUID parameter.

Extend `financial_reservations` with RESOLVED terminal state retaining claim identity.
Extend `financial_budget_events` with an optional unique resolution FK and kind RESOLVE,
requiring no posting_id, exact terminal receipt/reservation revision, held_delta equal to
negative original hold, expense_delta zero and matching unchanged actual-expense projection.
Existing EXPENSE events remain the only way this subsystem applies accepted expense deltas.
A corrected actual cost after closure is still recorded/reconciled, even over cap; it never
reopens dispatch permission or deletes the original receipt. No billed facts are clipped.

## Transaction and trust

The finance service authenticates provider/account evidence and complete retry/effect
closure outside SQL locks through the enrolled adapter. A certificate constructor/hash or
per-generation usage callback is not authentication. The trusted source implementation and
custody remain required before enablement; an unsupported provider returns unknown.

A restricted financial command then takes C0/R0 service/global-stop guards, R1 account
UPDATE -> budget UPDATE -> current enrollment SHARE in fixed order, complete current ledger
reconciliation and current enrollment eligibility. It locks the exact reservation at its
later rank with no upgrades, rereads all captures/receipts and fresh server clock after
waits, rejects changed request/claim/revision, and verifies complete effect provenance.
Before any release, query the WHOLE invocation attempt census with a100-row bound plus
one overflow sentinel, comparing exact count/contiguous original ordinals/IDs/revisions to
the retained receipt rows and authenticated verifier challenge. An omitted unknown sibling,
partial page, changed revision or fresh attempt invalidates the decision. R1 account UPDATE
must also serialize ALL attempt preparation/transition writers for this account before
any R2+ locks. The successor attempt guard must participate; no legacy writer drain is
implicitly passed. Freshly reread census and all original hold/claim captures after waits
and final flush. The invocation inventory is part of the terminal request fingerprint.
This does not close or rewrite an invocation: a subsequently separately authorized new
attempt still needs its own admission and cannot reuse this older receipt/census.
No remote call occurs under SQL locks. Persist resolution/effects, RESOLVED reservation,
projection/event, audit and outbox in ONE root with durable operation arbitration. Recheck
freshness after final flush. Unknown commit is not a new settlement attempt: reconcile
using the original operation/receipt and never reuse a plan as later authorization.

Settlement may close an old claimed generation after account mode changes or quiescence:
its original generation is evidence, not permission for another dispatch. A current FINANCIAL
mode is NOT required to record real costs or safely close an authenticated old liability.
No mode-row lock is acquired late under the domain lock. Enrollment retirement must take
that same account UPDATE first, then enrollment UPDATE upfront; no SHARE->UPDATE upgrade.

A retry of the identical original resolution returns its immutable receipt without another
held decrement. Changed evidence/content for an existing operation or reservation is a
retained conflict/refusal, never replacement. The dedicated conflict/outbox relations above retain the refusal in this same root;
no logging-only quarantine or exception-induced rollback of that evidence is acceptable.

No human tenant COMMAND/JOB login receives direct finance DML. The private finance owner
owns the private inner `bam_finance.apply_terminal_v1` entry. PUBLIC and ALL tenant
LOGINs (READ/JOB/COMMAND/PRIVATE) have NO EXECUTE, no membership in the owner and no raw
finance DML. The only proposed EXECUTE grantee is the existing authenticated outer
component's NOLOGIN `bam_auth_owner`, conditional on auth-owner review of the exact typed
human/job/service authority and enrolled verifier handoff. No worker obtains COMMAND or
forges a human session. If that outer component is absent/unreviewed, the migration must
leave the inner entry with ZERO runtime grantees; do not create an alternate finance login
or bypass path. The outer component authenticates current authority on the SAME root and
supplies verified custody-bound evidence, never a client-selected issuer/receipt boolean;
PUBLIC/default EXECUTE and routine/schema ownership must be audited with actual LOGIN
negative tests. The current owner-only prototype is not that production role boundary.

## Migration, rollback and qualification

Freeze named constraints and trigger bodies, use NOWAIT parent/table locks plus exact
parent-shape/default-ACL/collision preflight, and make failure atomic. Do not modify any
historical migration. No adoption/repair/backfill or old hold release is automatic.
Upgrade keeps every financial identity/event/source row. Downgrade refuses if any new
receipt/effect/enrollment history exists or any RESOLVED event/state depends on it; no
CASCADE, purge or lossy conversion to RELEASED/UNKNOWN. Restore original guard semantics
only after the explicit empty downgrade path is proven.

Required isolated PG acceptance: canonical single-head drift/empty roundtrip; legacy rows
unchanged; owner-only grants; concurrent duplicate resolver; changed-content conflict with
committed quarantine/outbox; receipt/hold/event atomicity and rollback; complete zero vs
missing evidence; partial invoice/unknown hold retention; credit/correction/over-cap facts;
account-first posting/resolver barriers; enrollment retire/expiry waits and postflush clock;
wrong account/currency/claim/attribution/epoch/source effects; nonempty/busy/drift rollback
refusal; real restricted-role no raw DML/EXECUTE. Real provider/source finality and hosted
custody/restore are separate acceptance, never inferred from synthetic signatures or tests.

## Exact verification-port amendment before DDL

`InvocationReconciliation` is REQUIRED by `TerminalRequest`: immutable bounded census,
original invocation, contiguous attempt ordinals, IDs/revisions, request and held-claim
captures, explicit per-attempt closure evidence. The resolution planner refuses ANY
UNKNOWN/INCOMPLETE sibling before returning a release plan, even if a fresh certificate
claims the target alone is final. A constructor/count is not SQL completeness: the future
private reader must produce it from the serialized complete census described above.
VERIFIED_ZERO remains an explicit resolution + RESOLVE event + outbox, never deletion.
The current0094 settlement API continues to refuse and no0096 DDL is present yet.

## Local schema and guarded-entry candidate

The local candidate is now `0096_terminal_finance_resolution` (32 characters, avoiding
Alembic's version column limit), down0095. The earlier34-character sketch name is not a
second revision. Model discovery includes the six new relations; all are deny-first global
financial authority with zero generic exposure. No table contains a NULL tenant wildcard.
The schema is source code only: no application/server database has been migrated.

The self-contained migration freezes all six table/index definitions and the old/new guard
bodies. It refuses namespace/table collisions, unexpected default privileges, changed
parent guard owner/body (whitespace-normalized comparison), busy parents and a preflight
size above100000 existing holds/events. That threshold is a conservative migration-path
refusal, not capacity evidence. All failure is in the caller migration transaction. Empty
downgrade restores the old guards/checks, removes the new column and drops only owned
objects without CASCADE. Any retained enrollment/receipt/effect/census/conflict/outbox,
RESOLVED state/event or later dependency refuses rollback rather than losing history.

The candidate entry recomputes original dispatch/hold/challenge/census/terminal hashes from
locked current sources, validates every invocation attempt and latest economic target,
requires complete account expense reconciliation and active current enrolled authority,
and then atomically writes RESOLVED state, exact held decrement, zero expense delta,
explicit event, audit and outbox. Existing net actual expense is preserved. Final flush/
deferred checks revalidate freshness and refuse regressed clocks. Every attempt transition
now participates in the financial account guard; actual old/new writer conformance and
lock/flush barriers still need PG proof and drain review. There is no RPC inside SQL.

The entry is INVOKER in this disabled prototype. All functions and schema access are
revoked from PUBLIC; ZERO runtime execution/DML grants are installed. Production needs
reviewed minimal NOLOGIN ownership/security mode and the auth-owned outer authenticated
command boundary before any EXECUTE grant. A migration owner/superuser can administer the
prototype; that is not production caller containment. Real verifier trust, evidence/key
custody, source finality and financial-role qualification remain required activation gates.

Focused offline result:302PASS (unit/metadata/source/migration-import checks), strict mypy,
Ruff and Black checks on changed code/tests. Five new owned-PG migration cases are written
but NOT RUN while the auth runtime window is held. Positive financial settlement, full
restricted-role, wait/crash/replay and nonempty restore/downgrade acceptance are NOT yet
claimed. Full `make check` and production deployment remain NOT RUN/unauthorized. Do not
merge/publish/enable this candidate based on offline checks alone.

Final offline compatibility follow-up:333PASS6.40s includes31 existing financial SQL/inbox
composition cases after the minimal fixture gained its new FK parent and metadata graph.
The earlier9 missing-table failures and14 incomplete-metadata setup errors remain in
`local-work/terminal-sql-offline-evidence`, alongside final XML/log/source hashes. They were
fixture compatibility failures, not waived cases. Seven PostgreSQL cases are collected,
not executed. No container or remote service was started in this offline phase.
