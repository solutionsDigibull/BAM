# Admin UAT script (E16.6-T01)

Issue E16.6 (#145). The Admin journey on **staging**: tenant, project, masters, users and roles, and the refusals RBAC must give. **Written, not executed.** No run of this script has happened; the result table at the end is blank on purpose.

## Rules for a run

- Staging only, with the digests of the release under test (`docs/runbooks/deploy.md`). Record the release id, the image digests and the date before step 1.
- **Non-sensitive data only.** Use invented tenant, project and user names and the sample masters in `server/tests/fixtures` or a copy with fake values. No customer data, no real people's addresses (use `.test` or `.example` addresses: the API accepts them for dev and test tenants).
- One tester signs in as `sbam-admin`; a second account holds `sbam-fde` only, and a third FDE belongs to another tenant (for the refusal steps). The accounts come from the environment's Keycloak, not from a shared password.
- Each step has an expected result. A step passes only when the observed result matches. Link every failure to a defect issue. A critical or high defect blocks sign-off (see `readiness-checklist.md`).
- A defect found during UAT: fix, deploy by digest (`scripts/deploy.sh`), then re-run the affected steps and every step after them that depends on them.

## Steps

API paths are under `/api/v1`; the workbench screen is the same action. Cross-tenant or unassigned access answers **404**, never 403; a missing role answers **403**.

| # | Step | Expected result |
|---|---|---|
| A01 | Sign in to the Admin portal as `sbam-admin`. `GET /me`. | 200; roles include `sbam-admin`; the Admin navigation shows tenants, projects, masters, users, audit |
| A02 | Create a tenant with the operator tool: `python -m sbam_api.identity.tenant_cli create`. List it: `... tenant_cli list`. | `created <id>`, then listed; a `TENANT_CREATED` audit row exists (`GET /admin/audit`) |
| A03 | Edit the tenant (`PATCH /admin/tenants/{tenant_id}`), for example its display name. | 200; the change shows in the list and in the audit |
| A04 | Invite two users to the tenant: `POST /admin/users/invite` with roles `sbam-fde` (one) and `sbam-admin` (one). `GET /admin/users`. | Both listed; the invite for a role other than `sbam-admin` or `sbam-fde` is refused with a validation error |
| A05 | Change a user's roles or deactivate one: `PATCH /admin/users/{user_id}`. | 200; a deactivated user cannot sign in; the audit shows who did it |
| A06 | Create a project: `POST /admin/projects`. Get it: `GET /admin/projects/{project_id}`. | 201; the project belongs to the tenant of the Admin |
| A07 | Assign the FDE to the project: `PUT /admin/projects/{project_id}/members`; read it back with `GET .../members`. | The FDE appears; the project shows in `GET /projects` for that FDE only |
| A08 | Masters: list the master types (`GET /admin/master-types`); upload and parse the masters workbook (`POST /admin/masters/parse`); add one entry (`POST /admin/masters/{master_type}`) and a bulk set (`.../bulk`); read an entry (`GET /admin/masters/{master_type}/{entry_id}`). | Parse reports rows and problems per row; accepted entries are listed; a bad row is refused without losing the good ones |
| A09 | Version and retire a master entry: `POST .../{entry_id}/versions`, `POST .../{entry_id}/retire`. | A new version appears; the retired entry is not offered for new use but history is kept |
| A10 | Edit a master list: `PUT /admin/master-lists/{key}`; edit a master document: `PATCH /admin/master-documents/{document_id}` (list: `GET /admin/master-documents`). | Changes saved; the audit shows them |
| A11 | Archive the project: `POST /admin/projects/{project_id}/archive`. | The project is archived and read-only: a write by the FDE answers 409 `PROJECT_ARCHIVED`; its data is kept |
| A12 | Read the audit: `GET /admin/audit`. | Every Admin action above has a row with actor, time and tenant |

## Refusal steps (RBAC and tenant isolation)

| # | As | Request | Expected |
|---|---|---|---|
| R01 | FDE (`sbam-fde`) | any `/admin/...` route, for example `GET /admin/tenants` | 403 (the exact code is in `server/tests/security/rbac_matrix.yaml`) |
| R02 | Admin of tenant 1 | `GET /admin/projects/{id}` of a project of tenant 2 | 404 |
| R03 | FDE assigned to project P | `GET /projects/{other project of the same tenant}` | 404 (unassigned) |
| R04 | FDE of tenant 2 | any project route of tenant 1's project | 404 |
| R05 | Admin | an FDE route that changes a project, for example `PUT /projects/{p}/goal` | 403 `WRONG_PORTAL` (portal and role are separate) |
| R06 | Anonymous | `GET /me` without a token | 401 `UNAUTHENTICATED` |
| R07 | Deactivated user | `GET /me` with a token minted before the deactivation | refused; the rule is covered by `server/tests/security/test_token_lifecycle.py`, here confirm it on staging and record the status seen |

The automated RBAC and IDOR matrix is `server/tests/security/rbac_matrix.yaml` (run by `server/tests/security/test_rbac_matrix.py` and `.github/workflows/rbac-idor.yml`). This script confirms the same refusals on a deployed staging with real accounts; it does not replace the matrix.

## Result table (fill in at the run)

| Step | Pass / Fail | Observed | Defect link |
|---|---|---|---|
| A01..A12, R01..R07 | open: not run | | |

## Sign-off record (E16.6-T07)

To be completed after a passing run, with no open critical or high defect: Admin signer name, date, release id, image digests, delegate if the signer was unavailable (and who delegated). Store the filled record in the release PR or `docs/uat/records/` (create it with the first record). See `readiness-checklist.md`.
