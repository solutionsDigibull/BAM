# Engineering review and stabilization, 2026-12-01

The repo owner asked for one session to audit the repo, fix the CI failures, fix the cross-device memory bug, slim
the Docker images, plan the sandbox migration, and review the governance rules. This page records the outcome,
the decisions behind it, rollback steps and what is still open. Baseline: `dev` @ `e454d541`.

## 1. CI and branch protection

| Finding | Evidence | Outcome |
|---|---|---|
| Every job failed on 2026-11-30, 11:16–11:56 UTC | Run annotation: "recent account payments have failed or your spending limit needs to be increased" | Billing is restored. Re-runs go green. |
| Branch protection on `dev` and `main` was **off** (#205 had turned it on 2026-11-26) | `GET …/branches/{dev,main}/protection` returned 404 | Restored with #205's rules: 23 checks, `enforce_admins`, no force-push, no deletion. Rollback: `gh api -X DELETE repos/solutionsDigibull/BAM/branches/<b>/protection` |
| `dev` red on `unit` and `playwright-smoke` | #1292 and #1290 merged together while protection was off, which gave two links named "Your projects" | #1297 merged (duplicate #1298 closed) |
| `dev` red on `secret-scan` (6 findings) | 2 storage-key names, plus 4 master-entry ids on the stale `test-sample` ref (CI scans every ref) | #1302: anchored allowlists. A full history scan is clean, and random values are still caught. |
| `/ship` and `/next-issue` told sessions to rebase on `upstream/main` and open PRs against `main` | Skill text vs AGENTS.md | #1308: both target `dev` and merge. AGENTS.md records the lessons above. |

## 2. Cross-device assistant memory (#1303)

**Root cause:** the BuLLM Assistant thread was stored only in the tab's `sessionStorage`, and nothing kept it on the
server. Another device, browser or tab started empty. The key also wasn't per user, so it could leak between users
in the same tab.

**Fix (#1305):** `GET`/`PUT /api/v1/projects/{id}/assistant-thread`, stored per tenant, user and project.
- ETag/If-Match on writes; 404 across tenants and for unassigned or missing projects.
- Migration `0076_assistant_threads`.
- The client loads the thread on mount and saves it after each change.

**Evidence:**
- API tests: 11 passed.
- `tests/security`: 2066 passed.
- Live stack check (#1319), with two Keycloak sessions for the same FDE:
  - A `PUT` gets 200 and ETag "1"; B `GET` returns the same thread.
  - B with a stale ETag gets 412.
  - Another FDE sees an empty thread.
  - Another tenant gets 404.
  - The Playwright test with two browser contexts passes.

**Same class of bug, also found:**
- #1257: the admin Activity log used one key for the whole browser. Fixed on the PR: one log per tenant and admin.
- #1309: step approvals, improvement notes and the Step 3 run history are still browser-only. Open.

## 3. Docker images

Before, compressed (Docker Desktop containerd store):

| Image | Size |
|---|---|
| api | 145 MB |
| worker | 815 MB (≈2.3 GB unpacked, venv 2018 MB) |
| web | 78 MB |
| toolchain | 87 MB |
| promptfoo | 309 MB |
| skill-runtime | 217 MB |
| proxy | 44 MB |
| mock-api, llm-mock, egress-proxy | 48 MB each |

Only the worker was over 1 GB. Every large package in it is a real runtime dependency:
- LanceDB is Cognee's vector store.
- mypy is the build gate.
- pandoc does the SOW export.
- The Noto fonts are needed for CJK PDFs.

About 1.1 GB of it is reachable only through Cognee, and only `worker-knowledge` imports Cognee.

- **#1307 (merged):** `cognee` moved to a `knowledge` extra, and the lean worker is built with `EXTRAS=`. The lean
  worker is **373 MB compressed with a 700 MB venv (−54 % / −65 %)**. The full image is unchanged, so CI and release
  didn't change. The lean image refuses `sbam-knowledge` at preflight. Rollback: revert the commit.
- **#1313:** CI builds, scans and publishes `sbam-worker-lean`, and the release sets `SBAM_WORKER_LEAN_IMAGE`.
  Production picks it up at the next release.
- Not changed on purpose: the other images are already small. Python bytecode stays: the venv is read-only, so
  stripping it would slow every cold start. Test folders inside packages stay: deleting them is fragile.

## 4. Sandbox

CubeSandbox is already the only backend that certifies. `local-docker` never certifies.

The owner decided (2026-12-01) to **keep the local sandbox for CI for now**. No GitHub runner has KVM, so removing it
would leave CI with no real-container sandbox checks. #1310 holds the full removal inventory: what to delete, edit and
keep, plus the unused `DockerImportRunner`. It is blocked on a self-hosted KVM runner.

## 5. State machines

- The 7 governed machines match the design row for row (audit of 2026-11-27).
- A scan for direct `.state =` writes found no bypass. The only matches are the masters scan-run state, a staging
  projection rebuilt from `audit_log`, and the sub-skill workflow's in-memory mirror.
- Open: F-1, project archive bypasses the state-machine service (#1311). F-3 is guarded by #1312.

## 6. PRs

- **Merged:** #1297, #1302, #1305 (it includes #1304's contracts), #1307, #1308.
- **Fixed for the authors, who merge their own:**
  - Manish: #1274, migration renumbered to `0077`.
  - Chaithanya:
    - #1248, #1249, #1250, #1251: generated contracts regenerated.
    - #1258: nav conflict.
    - #1257: Activity log leak.
- **Note on #1249:** its migration must become the next free number before it merges.
- **Left on purpose:**
  - #1165 (`dev` → `main` release): an owner decision. It needs `sbam_app_db_password` on the dev VM.
  - CI runs through GitHub Actions only; the alternative self-hosted pipeline proposal was discarded by the project owner (#1406).

**Branch cleanup:** I deleted the 211 branches whose tip was exactly the merged PR head. The names and SHAs are kept
for restore with `git push origin <sha>:refs/heads/<name>`. Kept: the 82 branches with no PR, the 2 with commits
after their merge, and the 2 from PRs closed unmerged.

## 7. Incidents in this session

1. Deleting merged branches also deleted `1260-invitation-email-contracts`, which was the base of draft #1281, so
   GitHub closed #1281. I restored the branch at `fc0531e7`, reopened the PR and retargeted it to `dev`.
   *Lesson:* never delete a branch that an open PR uses as its base.
2. A conflict-resolution script ran in the main checkout because stale worktree folders made its "already exists"
   check pass. I aborted the stray merge with `git merge --abort`, and nothing was pushed. *Lesson:* always create a
   fresh worktree, and check `git rev-parse --show-toplevel` before any branch command.

## 8. Still open (needs people or infrastructure)

- A self-hosted KVM runner, for #1310 and for certifying sandbox runs in CI.
- The release decision for #1165, and the VM secret it needs.
- #1309 (browser-only workbench state) and #1311 (F-1).
- Local `compose/.env` files made before #433 and #1047 lack `SBAM_APP_DB_PASSWORD` and `MOCK_CONTROL_TOKEN`, and a
  short `COGNEE_USER_SECRET` leaves `worker-knowledge` unhealthy. Compare yours with `compose/.env.example`.
- The repo setting "Allow auto-merge" is off. Turning it on lets green PRs merge without anyone polling.
