# Internal session security transaction coordinator

Local implementation milestone after the #1411 policy and #1415 behavioral contract.
`identity/session_transactions.py` registers no route, store, migration, middleware or default
recovery provider. It does not change current browser/API authentication. Its tests use a
transactional fake, not PostgreSQL durability, lock or production acceptance evidence.

The customer-only coordinator requires an independently leased recovery fence, an isolated
security transaction factory and a trusted UTC clock. There is no optional/no-op/default
provider. Recovery permits last at most 60 seconds and bind customer context, deployment and
generation; they cannot be reconstructed from restored SQL. The provider must fence old
copies and drain accepted capabilities before advancing generations. Acquiring a provider
permit happens outside SQL; no provider calls or business writes happen under these locks.

Transactions must acquire reviewed live tenant/project/membership authority guards before
admission/lease locks and retain them through commit. Current authority is reread after
blocking loads and flushes. All status/grant writers must use compatible serialization;
a cached token role, epoch or middleware observation is insufficient. Placement across
control and tenant databases needs an explicit authority lease/drain boundary or co-location;
this module does not invent a distributed SQL transaction. SQL role/RLS and implicit
FK/autoflush/trigger wait graphs remain required adapter proof.

Operations evaluate a known customer lease or revoke that lease. They never enroll an
unknown binding, create a tenant, change operator scope, replace an admission generation,
verify an OIDC ceremony or consume an approval. `Binding` is trusted internal input after
identity/client validation, not HTTP JSON authority. Exact context and lease binding must
match before any victim security state is changed. Issuer/subject/IdP sid/app lease/client
and current grant epoch remain distinct.

The coordinator persists cumulative limits, observation time, terminal reason and a scoped
operation journal before reporting a committed result. Denial is returned after commit,
not thrown through a request rollback wrapper. A tentative human activity update is
re-evaluated against the original pre-touch lease after blocking flush: waiting must not
revive an expired lease or count as new activity. A captured terminal decision cannot be
reversed by a later looser observation in the same operation. Clock/fence errors refuse
without inventing a successful security write. Unknown commit acknowledgement is reported
as unknown; do not blindly retry external effects.

The adapter must uniquely reserve each operation ID under the authority/session guard and
atomically upsert its journal with the security state. Exact replay returns REPLAY and
never authorizes another business request; changed intent returns CONFLICT without claiming
it committed. Journal retention/tombstones must cover accepted replay/refresh horizons.
Replay resolution is not a new live-grant or freshness authorization. Commit/context-exit
failures preserve YES/UNKNOWN/NO knowledge without granting access. A result that expires
while commit/cleanup blocks is unavailable, even when its security state did commit.

`Result.authorizes` is only a current security admission result. It must not be retained
as a capability or authorize a later critical business commit after locks were released.
Critical commands need their own coupled live-authority/epoch serialization. Consumer
integration must distinguish intentional activity from refresh/polling and prevent a
browser from choosing an activity classification or trusted scope.

Remaining implementation: concrete schema and restricted-role SQL adapter, PG barriers,
externally authoritative recovery provider/custody, enrollment/challenge/tombstone generation
transactions, principal/all-device revocation and remote revocation outbox, API/refresh/logout
coupling, unified customer context resolution and real browser/Keycloak acceptance. Existing
approval.session_id remains the IdP sid; no app lease substitution occurs here.
