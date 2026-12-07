# Session transaction matrix and lock proof gate

Behavioral review for #1415; source inspected at `bf8f194c` (its preceding `a9d38601` differs
only by the hosting consumer checker). Static source evidence, not observed SQL locks or a
complete writer census. [Persistence contract](session-persistence-contract.md) defines proposed
operations. Existing ADR0050 Tenant-before-operation and post-block deadline semantics remain.

## Current paths

Paths below are relative to `server/api/sbam_api/`. Reads are not row locks unless stated.
ORM autoflush, FK/unique checks, triggers and audit flush can acquire additional waits.

| Path / source | Ordered actions | Required integration consequence |
|---|---|---|
| Initial executor: identity/invitation_provisioning.py step/_source, provisioning_repository.py claim | Scoped operation read -> Tenant FOR UPDATE -> populate_existing operation read -> invitation/actor read -> optional mirror read -> operation FOR UPDATE SKIP LOCKED -> fence/attempt write -> audit flush -> final flush/deadline -> commit | Initial peek is not authoritative after wait. Preserve Tenant-first, source/state refresh, current actor and final deadline |
| Remote work: invitation_provisioning.py step | Claim commits and Session closes -> prepare/activate/setup-mail RPC | No SQL lock/connection spans provider I/O. SQL fence cannot prevent a late remote effect |
| Publication: invitation_provisioning.py _lease_under_tenant/step/_source/_mirror | Tenant FOR UPDATE populate_existing -> leased operation FOR UPDATE -> clock after wait -> source/actor reread while operation held -> mirror insert/update+flush -> checkpoint -> audit -> final flush/time -> commit | Adding source/admission locks changes existing operation-held wait graph; no local source-before-operation retrofit |
| Refusal: invitation_provisioning.py _reject/_commit | Recheck owned lease -> owned mirror deactivate/IdP-sync mark if required -> FAILED retaining checkpoint -> audit+flush -> deadline -> commit | Domain refusal persists; no foreign mirror mutation, expired owner publication or rollback-erased refusal |
| Integrity retry: invitation_provisioning.py step | IntegrityError -> rollback -> fresh Tenant acquisition -> fresh leased operation/fence/time -> retry fields+audit -> final flush/time -> commit | All prior locks released; no cached source/epoch/time authorizes retry |
| Approval helper: identity/approval_repository.py locked | Scope + actor/IdP-session filter -> SELECT FOR UPDATE populate_existing | Repository does not implement assurance, Tenant acquisition, consume+operation or commit; caller still required |
| Legacy acceptance: invitations/repository.py accept_by_hash, service.py accept | Conditional Invitation UPDATE RETURNING -> User activation UPDATE -> audit+commit; miss may expire matching source+audit and commit before404 | No explicit Tenant lock here. Do not acquire Tenant after source write without proving coupled ordering; post-wait expiry needs review |
| Invitation revoke: invitations/service.py revoke | Scoped read -> If-Match -> versioned state update/flush -> audit+commit | Optimistic write, not explicitly serialized by executor Tenant lock |
| User grants: identity/service.py update_user, repository.py lock_tenant | Tenant FOR UPDATE -> user read -> last-admin check -> versioned user+IdP-sync flush -> audit+commit -> invalidate+remote convergence | Useful current guard; inventory other grant/status writers before treating Tenant lock as universal authority serialization |
| Project assignment: projects/service.py set_members | Project get_for_update -> user/current-membership reads -> removed-row DELETE + sorted new INSERT/flush -> audit+commit -> invalidate | Project-first path. Adding Tenant under Project would invert a Tenant->Project caller; prove epoch/guard protocol before retrofit |
| Auth lookup: core/request_session.py request_scoped | Shared request session yields -> remaining read transaction rolled back when settle=True | An adapter cannot rely on this read-settlement wrapper to commit session security updates |
| Logout: identity/revocation.py SqlSessionRevocations | Sweep/read/add denylist -> commit; IntegrityError rollback | Existing sid-only/fixed-horizon behavior is not durable admission/issuer-qualified monotonic revocation |
| Audit: audit/repository.py record | bind tenant if unset -> add audit -> session.flush | Flush can write all pending business objects and wait on their constraints before audit. NULL platform audit needs explicit platform scope |

See [executor source](../../server/api/sbam_api/identity/invitation_provisioning.py),
[lease repository](../../server/api/sbam_api/identity/provisioning_repository.py),
[approval helper](../../server/api/sbam_api/identity/approval_repository.py),
[legacy accept](../../server/api/sbam_api/invitations/service.py),
[project assignment](../../server/api/sbam_api/projects/service.py),
[user grants](../../server/api/sbam_api/identity/service.py),
[request settlement](../../server/api/sbam_api/core/request_session.py), and
[audit flush](../../server/api/sbam_api/audit/repository.py).

## New-path protocol still to be selected

Authoritative enrollment/replacement, activity/step-up, revoke-all, context epoch, session-bound
approval consumer and recovery admission are unimplemented. Their contracts do not constitute
existing SQL authority. For each adapter record exact statements, row identities, lock modes,
implicit waits, trusted context, grant reread, server-clock samples, security-result commit,
critical business serialization point, rollback path and external effects after commit.

Required invariants before selecting any global order:

- Tenant precedes operation in tenant executor transactions, including every rollback/retry.
- No path holding admission/session may subsequently acquire Tenant. Multi-context A/B and B/A
  callers need one stable scope order or a proven epoch/CAS protocol without cross-order waits.
- Current operation-held source access must be included alongside new source/approval locks;
  a source-before-operation rank list alone is not an executable protocol.
- A guard serializes only writers that use it. Inventory login refresh, IdP sync, tenant lifecycle,
  all user/project grants, invitation expiry/revoke and operator/recovery writers, not only the
  listed functions. Unexamined paths remain scope gaps, not passing evidence.
- Sample trusted clock and refresh authority after blocking locks and blocking final flush.
  No connection/row lock across provider I/O. Retry entire bounded transaction with same intent;
  never repeat external effects as a side effect of transaction retry.
- Admission decision at middleware start does not authorize a later critical commit under stale
  grants. Define serialization with revocation using reviewed locks or conditional epoch checks.

[PostgreSQL16 locking](https://www.postgresql.org/docs/16/explicit-locking.html) and
[Read Committed semantics](https://www.postgresql.org/docs/16/transaction-iso.html) explain the
mechanisms; they are not proof of current BAM lock behavior or a replacement for execution.

## Required PostgreSQL barriers and activation gate

Future tests, all pending for proposed adapters:

| Case | Controlled interleaving | Required outcome |
|---|---|---|
| L01 | Existing source-first acceptance/revoke vs Tenant-first executor/new confirm | Chosen coupled protocol has no lock-order inversion; no pre-wait source snapshot authorizes |
| L02 | Post-provider operation-held source read vs new source/approval-lock writer | Full wait graph tested; no source-before-operation assumption bypasses current path |
| L03 | Role revoke/expiry while waiting for Tenant, operation, mirror or audit flush | Current authority reread and final post-block deadline refuse stale publication |
| L04 | Project-first assignment removal vs session admission/critical command | No Project->Tenant inversion; assignment loss obeys defined next-command boundary |
| L05 | Integrity rollback then competing Tenant/fence/source mutation | Fresh Tenant-first acquisition, state/fence/time recheck; stale claimant cannot publish |
| L06 | Two contexts A->B vs B->A plus revoke-all | Deterministic scope protocol; no admission-held->Tenant wait; no unknown-context bypass |
| L07 | Wrong OTP/session-expiry denial through HTTP exception/rollback wrapper | Attempt charge/tightening/terminal outcome commits while refused business mutation does not |
| L08 | Old consumer at rollout, old worker/Temporal/SMTP copy after recovery | Drain/fence incompatible callers; externally current recovery generation/high-water prevents resurrection and obsolete effects; reconcile already-accepted remote calls |

Use owned disposable PostgreSQL, actual restricted roles, synthetic fixtures, bounded lock/statement
timeouts and explicit barriers. Record full failures, SQL role/release/schema identity and relevant
wait graph. SQLite, a default table-owner role, selected old1394tests or an arbitrary sleep cannot
prove the new protocol. No timeouts/assertions are weakened to fit a result.

Before activation: all writer paths reviewed, actual-role RLS/cross-parent/context-reset tests pass,
old incompatible consumers drained, enrollment+API/refresh/logout/restore coupled, current operator
foundation reviewed, and real Keycloak/browser acceptance complete. External recovery ledger
provider/custody and per-domain key/session compatibility remain unresolved gates. No migration,
role grant, route, runtime setting or live database change is authorized by this document.
