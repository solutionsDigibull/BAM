# Fixed-principal restrictive RLS barrier

D03 mechanism only: `install_fixed_tenant_policy(connection, target)` is an explicit
maintenance-only installer, not startup wiring, a migration or an enabled human adapter.
It adds no privileges, accepts only a plain nonpartitioned table with a UUID scope column,
checks the protected helper shape, locks the target ACCESS EXCLUSIVE NOWAIT and rechecks
its identity before atomic DDL. Existing reserved policy names refuse rather than being
adopted or replaced. Partition/foreign-table coverage requires a separate reviewed slice.

A RESTRICTIVE policy ANDs the fixed session_user mapping's exact non-NULL tenant with all
permissive policies. A separate permissive fixed-identity policy allows legitimate cases.
Thus an old permissive GUC/bypass policy cannot OR around the tenant barrier. ENABLE+FORCE
also prevents ordinary table-owner bypass; PostgreSQL superusers/BYPASSRLS stay trusted and
must never be runtime principals. The scope helper's credential SHARE guard precedes R0.

Policies grant no SELECT/DML/EXECUTE. Synthetic tests deliberately grant DML to exercise
WITH CHECK; production critical tables must still deny raw DML and use joined, actor-verified
procedures. Tenant filtering is not current global/session/project/private authorization.
Generic read/job SQL credentials must never gain human/private procedure access. Routine
owners and the original authenticated caller need reviewed helper/schema privileges; a
SECURITY DEFINER owner alone is not an actor or tenant identity.

No unmapped platform/vendor/legacy principal gets a hidden bypass branch. Consequently,
enabling this on a current BAM table before its platform/worker/guarded caller closure
would break those paths. That is a rollout gate, not justification for a universal runtime
fallback. Existing API/worker pools and policies are untouched by importing this module.
Select each actual table, read fields and private/domain procedure contract with its owner;
D05/D06 must integrate authority and all-writer contracts before runtime adoption.

Use only a fresh approved maintenance transaction after old-writer drain. Never call it
while holding request/domain locks. A busy table refuses immediately; an enclosing rollback
undoes the DDL. Removing a committed security barrier is a non-equivalent security rollback
requiring separate review/authorization. No auto-repair, policy deletion, live DDL or data
purge is authorized by this local implementation. RLS does not hide every FK/unique/catalog
existence side channel, and dedicated-cell administrative containment is not claimed.
