# Terminal finance qualification and handoff

LOCAL0096 candidate: not PostgreSQL-qualified, not enabled, not deployment approval.
Auth/hosting owns its current runtime slot. Do not infer release from an empty Docker list;
wait for the actual terminal cleanup handoff before taking a sequential owned fixture.

## Prepared automatic PostgreSQL cases

Run `server/tests/unit/test_terminal_finance_postgres.py` only through the DBA-owned
synthetic harness, which provisions a new cached PostgreSQL16.15 instance at384MiB memory
and memoryswap,1CPU, networknone and a unique labelled container/socket. Startup and runtime
require3072MiB available memory with the recorded3-sample pressure stop, maximum20minutes,
finite SQL/test timeouts, full source/resource/error logs and verified owned cleanup.
No pull/build/install, demo/live DSN, inherited service credentials or customer data.

The seven prepared cases cover canonical upgrade/check/empty roundtrip and table/routine
owner-only ACLs; busy-parent atomic refusal; namespace preservation on collision; unknown
default-ACL refusal; parent-guard drift refusal; an actual restricted LOGIN denied schema,
function, raw-finance SELECT/INSERT and SET ROLE; and retained enrollment causing nonempty
rollback refusal. Every case creates only owned synthetic databases/roles. A missing
explicit fixture SKIPS: that is NOT PostgreSQL acceptance.

## Required next executable cases, not yet credited

Build a complete real0095 invocation/dispatch/hold/claim/policy/event fixture plus a
synthetic enrolled finance authority and retained verified expense source, then prove:

- Positive final and explicit verified-zero receipt/census/effects -> exactly one RESOLVED
  hold, exact held decrement, unchanged actual expense, immutable event+audit+outbox.
- Two independent resolvers for the same operation/claim: one effect, exact immutable replay;
  changed contents commit a conflict/outbox rather than roll back required quarantine.
- Unknown/incomplete sibling, omitted last attempt, wrong ordinal/revision/request/claim,
  new attempt after verification, stale mode capture and wrong account/currency/attribution
  all refuse. No partial pages or missing measurements become complete zero.
- Latest correction/credit targets are applied once; original+corrected economic identities
  do not double count. Above-cap actuals remain recorded and subsequent admission denies.
- Actual expense writer/account guard versus resolver wait barriers; all attempt preparation
  and transition writers participate in the account guard before lower ranks.
- Retirement/expiry while blocked, regressed clocks, expiry after final writes/deferred
  validation: whole SQL effect rolls back and original claimed liability remains.
- Crash/connection loss before/after receipt/effects/event/outbox and uncertain commit:
  reconcile with original IDs; never mint another attempt or release by lease expiry.
- Source-key versions with whitespace, quotes and Unicode produce the same canonical
  verifier hashes in Python/SQL. Nothing is accepted using a different serialization.

The private candidate entry is INVOKER and has ZERO runtime grantees. Production minimal
NOLOGIN ownership/security mode and the auth-owned outer human/job/service command must be
reviewed and tested together before grants. A migration owner/superuser fixture is not proof
of production administrative containment. Real provider finality, verifier/key custody,
external recovery fencing and hosted scale/restore remain distinct gates, not mocked away.

## Compatibility and evidence

Current ORM financial events include the new nullable resolution FK. Tests against the
old0094 schema must use historical SQL only, or upgrade to current head before using the
current ORM; `test_financial_reservation_repository_postgres` now does the latter. The
minimal SQLite fixture resolves model metadata and includes the new receipt parent while
preserving its old admission/replay/uncertain/cancel assertions. Initial missing-parent and
missing-metadata failures are retained in the DBA artifact directory, not discarded.

Full `make check`, actual0096 execution and the cases above are pending. Never report all
DB work complete, merge the unqualified candidate, reset/purge or enable FINANCIAL traffic
on the basis of Python imports, metadata compilation, synthetic certificates or public200.
