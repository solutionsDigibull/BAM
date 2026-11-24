# FDE UAT script, including Commit and Staging (E16.6-T02)

Issue E16.6 (#145), with the 2026-11-18 update: the flow now ends at **Commit** (#766) and a **Staging** run (ADR [0032](../adr/0032-staging-replaces-the-pre-commit-preview.md), [0039](../adr/0039-commit-starts-staging-before-it-registers.md)), then the registry hand-over; promotion to production is a later issue (#148) and is not in this script. It replaces "upload to export" and "frozen 1.0.0, export checksums verify". **Written, not executed.** The result table is blank on purpose.

The FDE never creates a Workflow: SBAM generates it from the approved SOW. No step below creates one; a tester who looks for a "new workflow" button should find none.

## Rules for a run

- Staging only, release digests recorded first (see `admin-uat.md`). Non-sensitive project data only: invented goal and company, documents with no customer or personal data (the fixtures in `server/tests/fixtures` are a start). Never upload the EICAR sample to a shared staging without telling its owner (step F04 uses it deliberately, once).
- Use the Admin UAT's tenant and project, with the FDE assigned to it (`admin-uat.md`, A06 and A07).
- Staging needs the real model profile and a certifying CubeSandbox host for the build and test stages. Without them the script runs only up to F05 (see the readiness checklist for what stays open).
- API paths are under `/api/v1`. A failure links to a defect issue; a critical or high defect blocks sign-off. A defect found during UAT is fixed, redeployed by digest and the affected steps are re-run.

## Steps

| # | Step | Expected result |
|---|---|---|
| F01 | Sign in as the assigned FDE; `GET /projects`. | Only the assigned project is listed |
| F02 | Set the project goal (`PUT /projects/{p}/goal`, with `If-Match` from the project's ETag; read it with `GET .../goal`). | 200; the goal shows in the workbench; a stale `If-Match` is refused |
| F03 | Upload 2 or 3 clean documents (PDF, DOCX or XLSX) in the workbench (Step 1): `POST /projects/{p}/uploads` announces them, the tus upload follows. `GET /projects/{p}/documents`. | Each document goes UPLOADED, SCANNING, PARSING, PARSED. The page shows progress and the final state |
| F04 | Upload the EICAR test file once. | The version is REJECTED with code MALWARE and is quarantined; it never reaches PARSING |
| F05 | Press retry on a document that failed (or, if none failed, skip with a note): `POST /projects/{p}/documents/{id}/retry`. | 202 with a run; the document is processed again |
| F06 | Start processing: `POST /projects/{p}/pipeline/start` (with an `Idempotency-Key`); `GET /projects/{p}/pipeline`. | 202 with a run; a repeated key starts nothing new; the stages advance ingest, knowledge, okf, sow |
| F07 | Open the knowledge explorer: `GET /projects/{p}/knowledge`, the graph (`.../{kv_id}/graph`), a node. | The graph loads; nodes show their sources; the knowledge version is READY |
| F08 | Open the SOW draft: `GET /projects/{p}/sow`, versions, a citation (`.../citations/{okf_ref_id}`). | A draft exists; every claim cites a source; a diff between versions works |
| F09 | Edit the SOW (`POST /projects/{p}/sow/versions`) and approve (`POST .../sow/versions/{version}/approve`). | A new version; after approval the pipeline leaves `wait_sow_approval` |
| F10 | Watch the workflow SBAM generates: `GET /projects/{p}/workflows`, macro skills (`.../macro-skills`), the ISATVON validation (`POST .../isatvon/validate`), the ISATVON export (`GET .../isatvon/export.xlsx`). | Macro Skills and Sub-Skills appear; validation passes or lists exact problems; the workbook opens |
| F11 | Press Generate (`POST .../workflows/{w}/generate`). Open builds and the timeline (`GET .../builds`, `.../timeline`). | 202; builds start; the timeline shows each stage; the release target is 4 parallel builds without degradation (PLAN §28); the rest queue |
| F12 | Open a Sub-Skill: gates (`.../sub-skills/{sub}/gates`), code and files (`.../code`, `.../code/files`), test runs and traces (`.../sub-skills/{sub}/test-runs`). | Gate rows with results; code is read-only; test runs show verdicts, not the code's output |
| F13 | Provoke a recoverable stop (needs the sandbox host: stop it, see `sandbox-host.md`). Then bring it back and press Retry (`POST .../sub-skills/{sub}/retry`). | A Sub-Skill sits in `TESTING_BLOCKED`; after Retry the tests run again; no correction was spent |
| F14 | Handle a held patch if one appears: `GET .../held-patch`, then `.../accept` or `.../reject`. | The decision is recorded and the build continues |
| F15 | Wait for certification: `GET .../workflows/{w}/certification`, the versions list (`GET .../workflows/{w}/versions`), the manifest (`GET .../manifest`). | Certification evidence lists the gates and a `CUBESANDBOX` test run. A run that ended `LOCAL_DOCKER_NONCERT` never certifies |
| F16 | **Commit** (`POST .../workflows/{w}/commit`, 202, with `Idempotency-Key` and `If-Match`). Poll `GET .../commit`. | The stages go recheck, freeze, start_staging, register; the version is frozen and immutable afterwards (a later write answers 423) |
| F17 | **Staging:** the workbench switches to the orange Staging toggle in the same login. `GET .../workflows/{w}/staging`. | Status goes `PENDING_RUNTIME` then `RUNNING`, health `HEALTHY`; the generated UI loads from `.../staging/ui/index.html` with the strict CSP; the entry shows in `GET .../registration` with the container's digest, the certified one (no rebuild) |
| F18 | Use the workflow in Staging: run a representative task through the generated UI. | The task completes; the call from the UI goes through `POST .../staging/mcp` |
| F19 | Egress: from Staging, call a host that is not declared. | Refused (403 from the egress proxy) and logged; see `staging-runtime.md` |
| F20 | Commit a newer version of the same workflow (re-run F11 to F16 for a small change). | The new container starts, the old one stops and is recorded SUPERSEDED |
| F21 | Verify immutability: try to change the frozen version (a Sub-Skill edit or a new certification of the same version). | 423 for the frozen version; changing needs a new version |
| F22 | Check the audit and notifications: `GET /notifications`, and as the Admin `GET /admin/audit`. | Each stage change and each human decision has an audit row with actor and time; the FDE got the in-app notices for blocked or finished work |

The final export (`POST /projects/{p}/workflows/{w}/versions/{version}/export`, 202; a 302 download on the matching `GET`) still exists. If the release uses it, add a step that downloads the bundle and checks its checksum against the manifest; the issue's update (2026-11-18) replaced "export checksums verify" by F16 and F17, so it is optional here.

## Refusal steps

| # | As | Request | Expected |
|---|---|---|---|
| FR01 | FDE not assigned to the project | any project route | 404 `NOT_FOUND` |
| FR02 | FDE of another tenant | `GET .../staging`, `.../staging/ui/index.html` and `.../staging/mcp` of this workflow | 404 each (tenant isolation, also proven in `scripts/staging-proof.sh`) |
| FR03 | Admin | `POST .../commit` | 403 `WRONG_PORTAL` |
| FR04 | FDE | `POST .../commit` with a stale or missing `If-Match` | refused with the problem+json code of the matrix; no stage starts |
| FR05 | FDE | the same `Idempotency-Key` twice on Commit and on `pipeline/start` | one run; the second call returns the first run |
| FR06 | FDE | a write on a frozen version | 423 |

## Result table (fill in at the run)

| Step | Pass / Fail | Observed | Defect link |
|---|---|---|---|
| F01..F22, FR01..FR06 | open: not run | | |

## Sign-off record (E16.6-T07)

To be completed after a passing run with no open critical or high defect: FDE signer name, date, release id, image digests, the workflow's registry name and certified digest from F17, and a delegate if the signer was unavailable (and who delegated). Store it with the Admin record (see `admin-uat.md`).
