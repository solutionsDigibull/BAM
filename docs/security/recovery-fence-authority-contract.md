# Recovery-fence authority CONTRACT (RED, a37f03, 2026-12-12)

Status: **POSTED.** Baseline `integration/local-20261211`, head `0113`. Foundation: migration
`0085_customer_session_authority` (lease `recovery_generation` + `deployment_id`), the recovery permit
machinery (`identity/joined_runtime.py::RecoveryPermit`, `RECOVERY_LEASE_PATH`), `recovery/manifest.py`
(evidence inventory), and the fence inside `db/auth_admission_sql.py::admit_session_v1`
(`recovery_changed` deny). Reusable so a conforming recovery/restore-fencing writer lands AMBER; a NEW
recovery authority routine / grant / generation-rotation path is RED.

## The authority
A **recovery/restore or break-glass event** bumps the `recovery_generation` and/or `deployment_id`; every
customer session lease is bound to the generation + deployment it was admitted under, re-checked **under the
admission lock** on every request. A session minted before the bump (including one replayed from a restored
backup) is denied `recovery_changed`. This is the fence that stops a restored-from-backup or stale-deployment
session from being replayed after a recovery. It is privilege-affecting (it invalidates live sessions, and a
mis-set fence could fail OPEN), so it is RED.

## Invariants (non-negotiable)
RF1. **Fail-CLOSED.** A missing, stale, malformed, or mismatched recovery permit ⇒ refuse (`recovery_changed`
     / authority unavailable), NEVER allow. (Verified live: a `deployment_id` mismatch denies every joined
     mutation — the `routing_stack.sh` "routing-rehearsal" vs runtime "local" case.)
RF2. **Monotonic generation.** `recovery_generation` only ever increases; a restored/rolled-back deployment
     MUST present a strictly NEW (higher) generation so all prior leases are fenced out. A generation that
     repeats or decreases is refused. `deployment_id` identifies the deployment; a changed deployment is a
     changed fence.
RF3. **Short-lived, owner-only permit, published OUTSIDE SQL.** The recovery permit (`deployment_id`,
     `generation`, `valid_until`) is written by the deployment controller to an owner-writable-only file
     (never group/world), and the fence caps every permit at ≤30 s regardless of its `valid_until`. The DB
     never mints its own recovery permit.
RF4. **Re-checked under the lock, with clock discipline.** The generation/deployment match is re-read under
     the admission lock and the permit's validity re-checked against `clock_timestamp()` after the statement
     (as `admit_session_v1` does); an expired permit mid-statement rolls back, never commits.
RF5. **Manifest is evidence-only, never a capability.** `recovery/manifest.py` holds nonsecret digests and
     closure checks; it is "never a restore/release permit." Inventory/closure evidence MUST NOT be wired as
     an authority to restore, release a fence, or rotate a generation. Authenticity/custody/live-fencing/
     restore require independent adapters + isolated restore tests, kept separate from this authority.
RF6. **Rotation is audited break-glass.** Bumping the generation (recovery, restore, break-glass) is an
     explicit, audited operation performed by the documented procedure (a second super-admin / the runbook,
     `docs/runbooks/mfa-and-recovery.md`), never an implicit side effect of ordinary writes.

## RED / AMBER
A NEW SECURITY DEFINER routine that reads or rotates the recovery generation, any new grant/EXECUTE on the
recovery tables, any change to the `admit_session_v1` recovery branch, or any path that could let the manifest
(RF5) act as a release permit = **RED**. A writer that merely runs under the existing fence (binds to the
current generation/deployment and is refused on mismatch) adds no authority = **AMBER**.

## Mandatory tests
- Positive: a current-generation, current-deployment session ⇒ admitted.
- Negative/fail-closed: stale generation ⇒ `recovery_changed`; changed `deployment_id` ⇒ `recovery_changed`;
  missing/expired/malformed permit ⇒ refuse; generation that repeats or decreases ⇒ refuse.
- Replay: a lease captured before a generation bump, replayed after ⇒ denied.
- Separation: manifest/closure evidence cannot admit, release the fence, or rotate the generation.
