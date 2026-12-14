# Checked physical connection cleanup

SQLAlchemy PoolEvents.close is an early notification, not a closure receipt. In the locally
inspected SQLAlchemy2.0.54 implementation, _ConnectionRecord.__close dispatches it before
Pool._close_connection calls dialect.do_close; pool cleanup catches/logs driver exceptions.
A closed Connection wrapper can therefore coexist with an open DBAPI handle.

PhysicalCloseGuard installs per-owned-Engine close and terminate callables before first
checkout, and watches PoolEvents.connect (including replacement DBAPIs). It changes neither
the dialect class nor another Engine. A checked close must return successfully and, when
the DBAPI exposes closed, report true/1. For DBAPIs without that property, successful close
is the trusted driver's API contract; no SQL/network probe is issued to infer closure.
Driver errors become fixed redacted PhysicalCloseError before SQLAlchemy can log them.

NullPool PrincipalSessions retains the independently owned Connection and initial DBAPI
identity, then requires both logical cleanup and checked physical closure after disposal.
Any watched unclosed/replacement handle retains local/process/shared admissions. Unknown
handles remain strongly referenced for controlled recovery. Cleanup uncertainty preserves
an initiating exception/cancellation, or raises redacted PrincipalCleanupError. There is no
request-controlled budget reset and no false free-slot claim based on wrapper flags.

Pool integration port (owned by the pool implementer):

- Construct PhysicalCloseGuard(engine,on_closed=...,on_uncertain=...) before first checkout.
- Remove admission release from the early close event. on_closed(raw) runs only after the
  checked call succeeds; release the exact socket's admission there, then forget(raw) after
  consuming that receipt. Callbacks must be idempotent and do bookkeeping only.
- Capture each ConnectionBudgetLease returned by ExitStack.enter_context when dialing.
  on_uncertain(raw) must retain ALL those leases before unwinding/discarding the stack;
  otherwise context-manager finalization can return false capacity during garbage collection.
- Retain unknown sockets/engines and report uncertainty across retirement/eviction, not zero
  sockets/all drained. Do not restore hooks or forget an unconfirmed handle. restore() is
  only for a drained owned Engine with no watched unclosed handles.

Termination delegation emits one receipt. Restore refuses a changed hook owner. Install,
creation and per-connection cleanup must obey the owning component's lifecycle serialization;
this helper does not make unsupported concurrent use of a SQLAlchemy Connection safe.

Qualification:100unit/SQLite tests PASS0.69s, including9new physical-close cases, older
session/cleanup/budget/issuer regressions. Both raising and no-op DBAPI close reproduced
false normal exit on the baseline and now retain capacity. Tests also verify callback order,
retention through stack finalization, termination delegation, redaction, initiating error,
hook ownership and replacement handles. No PostgreSQL/runtime/full-make-check claim follows.
The pooled implementation is not wired by this commit; its owner must integrate and qualify
that path separately. No DDL, credentials, routes, remote actions or activation are added.
