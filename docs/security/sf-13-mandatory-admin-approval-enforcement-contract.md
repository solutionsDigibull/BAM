# SF-13 enforcement contract — mandatory approval for admin creation (RED, privilege-boundary change)

Status: ACCEPTED contract (substitute RED reviewer, 2026-12-12). Baseline `integration/local-20261211@e2815ce3`.
Closes SF-13. Activation dependency is MET (approval executor integrated + PG security gate green at e2815ce3).
Implementation is a builder task (AMBER once built to this contract); the tester verifies the acceptance set.

## The invariant
After this lands, a user may hold `sbam-admin` **only** as the committed outcome of the approval flow
(intent → OTP confirm → operation → executor → `apply_provisioning_mirror_v1` APPROVAL branch, which grants a
literal `['sbam-admin']` with every-call re-checks). No generic admin route may grant or elevate to
`sbam-admin`. `super-admin` remains ungrantable by any tenant route (already 422). This is the one and only
privileged-grant chokepoint.

## The vectors to close (every path that writes `portal_roles ∋ sbam-admin`)
On the baseline these all accept `sbam-admin` with only acr-2 `Admin` and no approval:
1. `identity/service.py::invite_user` — `POST /admin/users/invite` (INSERT portal_roles=roles).
2. `identity/service.py::update_user` — `PATCH /admin/users/{id}`: `roles` replaces `portal_roles` → **elevation** of an existing user to admin.
3. `invitations/service.py::create` — `POST /admin/invitations` and `POST /admin/memberships/invitations` (membership=True); the role lands at accept (`accept`/`accept_membership`, portal_roles from the invitation).
4. The routing-ON twins: `identity/joined.py::invite_via_runtime`, `invitations/joined.py::create_via_runtime`.
   Both legacy and routed paths MUST enforce — do not enforce only at the router.

## Enforcement (gate in the service layer, behind a policy flag)
- New policy flag `REQUIRE_ADMIN_APPROVAL` (settings; default ON at integration, but shippable OFF for staged
  rollout). When ON:
  - `invite_user`, `create` (and both membership modes), and their `joined` twins **refuse** any request whose
    role set contains a privileged role (`sbam-admin`; `super-admin` already 422). Refusal is a single,
    non-enumerating error on `roles` — e.g. `409`/`422` "the admin role is granted only through an approval
    (POST /admin/privileged-accounts/intent)" — never a partial grant, never silently dropping the role.
  - `update_user` **refuses** a change that would add `sbam-admin` to a user that does not already hold it
    (elevation). It still permits: demotion (removing `sbam-admin`), `active=false`, and any non-privileged
    role change. Idempotent no-op (roles unchanged) is allowed.
  - Non-privileged invites/patches (`sbam-fde`, member roles) are unaffected.
- The approval executor's own `create_target_invitation` is NOT a generic route and is unaffected — it is the
  sanctioned writer. Keep the gate in the admin-facing service functions, above the operation path.
- The `_check_roles` validator stays (super-admin 422). The new gate is an authorization check, not schema.

## Acceptance (PG + routing-ON, the "verify no bypass" the directive asks for)
With `REQUIRE_ADMIN_APPROVAL` ON:
- sf13a: `POST /admin/users/invite` with roles incl. `sbam-admin` → refused; no user row, no Keycloak invite, no audit grant. Same for the routed twin.
- sf13b: `POST /admin/invitations` (and `/admin/memberships/invitations`) with `sbam-admin` → refused at create; nothing to accept. Routed twin too.
- sf13c: `PATCH /admin/users/{id}` elevating an existing member to `sbam-admin` → refused; roles unchanged; demotion and non-privileged edits still succeed.
- sf13d: the approval flow still works end-to-end → one ACTIVE `['sbam-admin']` via the executor (ax07-style), proving the sanctioned path is the only one that works.
- sf13e: mailbox proof + OTP + current authority still enforced on the approval path (confirm consumes OTP; executor re-checks CONSUMED approval + ACTIVE initiating admin + ACCEPTED invitation every call — already covered by apr/ax, assert they remain green under the flag).
- sf13f: cross-tenant/concealment unchanged (another tenant's admin still gets the single 404); `super-admin` still 422 everywhere.
- sf13g (flag OFF): current additive behaviour preserved (regression guard for staged rollout).

## Rollout
Ship the gate with the flag, land it, then flip `REQUIRE_ADMIN_APPROVAL` ON in the integration baseline once
sf13a–f are green. Until ON, SF-13 stays `accepted` (tracked). When ON and green, move SF-13 to `fixed`.
No new authority routine, no new grant — this is an authorization gate on existing writers, so once built to
this contract it is AMBER/tester-verified; only deviations return to RED.
