# Approval executor (DRAFT for reviewer, RED: privilege-granting): a confirmed approval must reach a committed outcome

Status: proposal, no code. Basis: ADR 0050, the confirm service (`approval_service.confirm`, 13023174), the FDE executor
(`invitation_provisioning.step`) and the reviewed routines `apply_provisioning_mirror_v1` / `apply_provisioning_authorize_v1`.

## Today
`confirm` consumes the OTP and inserts ONE operation (source APPROVAL, state AWAITING_ACCEPTANCE, immutable snapshot =
`PrivilegedAccountIntent`: purpose CREATE or PROMOTE, target email, role `sbam-admin`, tenant). Nothing advances it: the
executor refuses non-INVITATION sources and `apply_provisioning_mirror_v1` grants only `sbam-fde` from an INVITATION source.
So a confirmed approval is a dead row. Hard requirement: it must reach COMPLETE (or a recorded FAILED), replay-safe.

## Proposed execution path (reuses the checkpoint machine: AWAITING_ACCEPTANCE -> PENDING -> PREPARED -> ACTIVE -> COMPLETE)
**CREATE (a new person becomes an admin).**
1. `confirm` (same transaction as today) also appends the target's OWN invitation: a tenant invitation row, roles
   `['sbam-admin']`, `created_by` = the initiating admin, deterministic id = `uuid5(approval id)`, queued through
   `email_outbox` (existing invitation mail). Accepting that link proves the TARGET mailbox (ADR 0050 decision 2). The
   existing anonymous accept routine already flips it ACCEPTED (it takes any role set; unchanged).
2. A discovery step (same shape as `invitation_discovery.discover`) moves an APPROVAL operation from AWAITING_ACCEPTANCE to
   PENDING only when its invitation is ACCEPTED AND the approval row is CONSUMED. Pure state transition, no remote effect.
3. The executor (`step`, routine mode) then runs prepare-disabled -> mirror CREATE_INVITED -> activate -> mirror ACTIVATE ->
   deliver setup, exactly like FDE, with `target_role = sbam-admin` (Keycloak: roles + organization + required actions
   UPDATE_PASSWORD and CONFIGURE_TOTP, already in `provisioning_provider._actions`).
**PROMOTE (an existing member becomes an admin).** No invitation: the executor verifies the existing mirror row (same tenant,
the immutable `target_user_id`, verified email equal to the snapshot), then ONE mirror write adds `sbam-admin` to its roles
and marks the IdP-sync outbox so `converge_user` updates Keycloak. Idempotent by role set.

## The privilege-granting part (the RED piece)
`apply_provisioning_mirror_v1` / `apply_provisioning_authorize_v1` / `provisioning_source_ok_v1` gain an APPROVAL branch:
* source authority re-checked on EVERY call: the approval row is CONSUMED, belongs to this operation (`source_id`), its
  snapshot equals the operation's; the INITIATING admin is still an ACTIVE `sbam-admin` of the tenant; the tenant is ACTIVE with
  an organization; for CREATE the target's invitation is ACCEPTED with roles exactly `['sbam-admin']` and the same email;
* grants only `sbam-admin` (never `super-admin`; a platform admin stays on the operator channel, 0108 pattern), only for an
  APPROVAL source; the FDE branch stays byte-identical in behaviour;
* PROMOTE adds exactly `sbam-admin` to an existing row owned by the operation's target (no adoption, no other column);
* every effect audited with ids only; JOB EXECUTE only (unchanged grant), no new caller.
Needs: the approval table readable by the routine owner (SELECT on `account_approvals(id,tenant_id,state,actor_id,
request_snapshot)`), one new migration only if the invitation link needs a column (proposal: none, deterministic id).

## Guarantees (each a PG test, as for FDE)
confirm without acceptance = not executed; accepted target + consumed approval = exactly one operation executed to COMPLETE;
initiating admin demoted or deactivated before activation = FAILED with no provider enable and a deactivated mirror; replay
and crash at every checkpoint resume without a second account/role grant; a project member or FDE can never be promoted by
this path; super-admin never.

## Side finding for the reviewer
The generic invitation and `POST /admin/users/invite` paths accept `sbam-admin` today with acr 2 and no OTP approval, so the
approval flow is additive until the policy that REQUIRES it is switched on (ADR 0050 rollout). Decide whether that switch is in
this batch.

## Questions
1. Approve the CREATE design (target's own admin invitation at confirm, discovery to PENDING)? Alternative: skip the invitation
   and rely on the provisioning setup email alone (weaker: the target mailbox is not proven before enable).
2. Approve the routine extension (APPROVAL branch, sbam-admin only) as a replacement of reviewed routines?
3. Is switching on "admin creation requires an approval" in scope now?
