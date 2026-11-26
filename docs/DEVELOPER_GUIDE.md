# Developer Guide — working on SBAM issues

This guide covers how to pick an issue, implement it in your fork and get it merged into `solutionsDigibull/BAM`.

---

## 1. How the work is organised

| Concept | What it means | Where to see it |
|---|---|---|
| **Epic** (`type:epic`) | One per plan phase (Phase 0–16). Never implemented directly; it closes when all its sub-issues close. | Issues filtered by `label:type:epic`; each epic lists its sub-issues |
| **Story** (`type:story`, `type:spike`, `type:chore`) | One unit of work of 1–5 days, with acceptance criteria. **This is what you pick up.** | Sub-issues of an epic |
| **Milestone** | Delivery checkpoint ending in a demo: M0 Foundation → M1 Admin + Ingestion → M2 Knowledge + SOW → M3 Breakdown + Build → M4 Test + Certify → M5 Harden + Go-live (+ Future) | Milestones tab |
| **Stream** (`stream:*`) | Who usually owns it: **A** platform/DevOps/security, **B** knowledge/LLM, **C** build pipeline, **D** frontend | Labels |
| **Priority** | `priority:P0` (MVP critical path), `P1` (MVP, not on the critical path), `P2` (future) | Labels |
| **Size** | `size:S` ≤1 day, `size:M` 2–3 days, `size:L` 4–5 days | Labels |
| **Phase** | `phase:00` … `phase:16` (matches the plan phase) | Labels |
| **Area** | `area:ingestion`, `area:codegen`, … (functional area) | Labels |
| **Blocked** | `blocked` = has unmerged dependencies listed in the issue body under **Blocked by** | Labels + issue body |

Useful issue searches (paste into the Issues search box):

```text
is:open label:priority:P0 -label:blocked no:assignee milestone:"M0 Foundation"     ← ready to pick, current milestone
is:open label:stream:B-knowledge -label:blocked no:assignee                         ← ready to pick in your stream
is:open assignee:@me                                                                ← your work
is:open label:blocked                                                               ← waiting on dependencies
```

---

## 2. Picking an issue

> Using Claude Code or another agent? The same rules are in [AGENTS.md](../AGENTS.md). In Claude Code, `/next-issue --lane Dn` does steps 1–4 for you and `/ship` opens the PR.

1. **Work in milestone order, in your lane.** Run `uv run scripts/unblocked_issues.py --lane D1|D2|D3`. It lists only the issues whose blockers are all closed, sorted by milestone, priority and how many issues each one unblocks. Lanes come from [TEAM_PLAN.md](TEAM_PLAN.md).
2. **Check that it's unblocked.** Every issue under **Blocked by** must be closed (`uv run scripts/unblocked_issues.py --check <n>`). If they're all closed but the `blocked` label is still there, remove the label.
3. **Prefer your lane, but help where the critical path needs it.** When your lane has nothing unblocked, take the top issue from another lane and say so on the issue.
4. **Claim it** before starting: assign yourself and add `status:in-progress`. When the PR opens, switch the label to `status:in-review`. If you can't self-assign, comment `I'm taking this`.
5. **One P0 story at a time per developer.** Finish or hand back before taking another P0.
6. **Read before coding.** Read the sections listed under **Docs** in the issue (`TD §…`, `PLAN …`), the parent epic's goal and exit criteria, and the rules in [ARCHITECTURE_OVERVIEW.md §7](ARCHITECTURE_OVERVIEW.md#7-golden-rules-non-negotiable).
7. **If the story is bigger than its size label**, split it: create sub-issues under the same epic, using the same title format, and link them in a comment.

---

## 3. Fork → branch → PR workflow

```text
solutionsDigibull/BAM (upstream, dev)  ◄──── Pull Request ────  <you>/BAM (fork)  ◄── push ── local branch
```

### One-time setup

```bash
gh repo fork solutionsDigibull/BAM --clone          # creates <you>/BAM and clones it
cd BAM
git remote -v                                       # origin = your fork, upstream = solutionsDigibull/BAM
```

### For every issue

```bash
git fetch upstream
git switch -c 42-tusd-upload-hooks upstream/dev    # branch: <issue-number>-<short-slug>
# … implement, commit …
git push -u origin 42-tusd-upload-hooks
gh pr create --repo solutionsDigibull/BAM --base dev \
  --title "[E4.2] tusd service + hooks + upload token + limits" \
  --body "Closes #42"
```

Keep your branch current with `git fetch upstream && git merge upstream/dev`. Never rebase or force-push a pushed branch.

### Commit messages

[Conventional Commits](https://www.conventionalcommits.org/) with the area as scope and the issue number:

```text
feat(ingestion): add tusd pre-create hook with size and count limits (#42)
fix(codegen): keep protected skeleton regions intact during assembly (#108)
test(identity): add cross-tenant IDOR cases for projects API (#51)
docs(adr): record Keycloak organizations tenancy decision (#14)
```

Types: `feat`, `fix`, `test`, `docs`, `refactor`, `chore`, `ci`, `build`, `perf`.

### Pull request rules

- **Title:** the issue title (`[E4.2] …`).
- **Body:** the [PR template](../.github/pull_request_template.md), starting with `Closes #<issue>`. It covers what/why, how to test, the issue's test-case IDs, hot files touched, and screenshots for UI.
- **Size:** aim for ≤ 400 changed lines, excluding generated files and lockfiles. Above ~600, split the work (contract → backend → UI).
- **Review:** at least **1 approving review**. A PR that touches a hot file also needs its owner's review: `server/contracts/` and the pipeline are owned by D3, API core/CI/client shell by D1, and Compose/Makefile by D2 (see [AGENTS.md](../AGENTS.md)).
- **Merge:** squash merge; delete the branch.
- **After merging,** look for issues your PR unblocks (search `is:open label:blocked "#42"`). Remove `blocked` from any whose blockers are now all closed.

---

## 4. Definition of Done (every story)

A PR is mergeable only when all of the following hold (from PLAN §26.4):

- [ ] Acceptance criteria in the issue are all ticked.
- [ ] Linked to the issue (`Closes #n`); the PR description references any decision IDs (`C-xx`, `O-xx`) it implements.
- [ ] API changes appear in OpenAPI, and TypeScript types are regenerated (no hand-edited generated files).
- [ ] Tenant/project authorization is implemented and covered by RBAC/IDOR tests.
- [ ] Server-side Pydantic validation is in place for all inputs.
- [ ] DB changes come with a reversible Alembic migration.
- [ ] State changes go through the state-machine service and write the audit log.
- [ ] Errors use problem+json and map to the failure matrix (TD §18) with user-readable messages.
- [ ] Logs/traces carry tenant, project, workflow and correlation IDs, and LLM calls are traced (Langfuse).
- [ ] Tests: unit + integration; Temporal workflow tests for workflow changes; E2E for user journeys.
- [ ] UI work has loading, empty, error and forbidden states.
- [ ] Docker image builds and passes the Trivy scan; `make up` still starts the stack.
- [ ] Docs/ADRs updated where behaviour or decisions changed.
- [ ] CI is green.

---

## 5. Coding conventions

### Python (`server/`)

- Python 3.12, **uv** for dependencies, **Ruff** + **Black** + **MyPy `--strict`**, **pytest**.
- FastAPI modules follow `router → service → repository`. Routers contain no business logic.
- **Every** repository query is tenant-scoped through the base repository. Cross-tenant or unassigned access returns **404**.
- Pydantic v2 models in `server/contracts` are the single source of truth. Never duplicate a contract model elsewhere.
- After changing a contract run `make contracts` and commit the regenerated `server/contracts/schemas/**` and `client/src/contracts/index.ts` together with the model. `make contracts-check` (part of `make check`, and the CI job **contract-drift**) fails, naming each file, when they differ. A new root model is one line in `server/contracts/sbam_contracts/registry.py`.
- No direct file I/O for project data. Use `StorageBackend`.
- No direct LLM SDK calls. Use the Bifrost client with an **alias** (`sbam-ocr`, `sbam-sow`, `sbam-isatvon`, `sbam-codegen`, `sbam-testgen`, `sbam-corrector`). Cognee, inside worker-knowledge, uses its own two (`sbam-knowledge`, `sbam-embed`), set in Compose.
- Long-running work runs in Temporal activities only. API handlers never block on parsing, LLM, codegen or sandbox calls.
- Temporal workflow code must be deterministic: no I/O, no `datetime.now()`, no randomness. Use `workflow.patched` for changes, and replay tests must pass.
- Secrets come from environment/Docker secrets only. Never commit `.env`.
- **State changes go through `sbam_api.state_machine`, never by setting `state` (TD §14.7, #41).**
  - **Model:** a model with a lifecycle mixes in `Stateful` and adds `state_check(MachineName.X)`.
  - **API handler:**
    `transition(sessions, user.context(project_id), TransitionCommand(model, id, event, Actor.FDE, str(user.user_id), correlation_id, expected_row_version=<If-Match>))`.
  - **Activity:** `Actor.SYSTEM`, `actor_id=SYSTEM_ACTOR_ID` and `idempotency_key="<temporal run id>:<step>"`, so a retry is a no-op.
  - **New entities:** use `apply_create(...)` with the machine's creation event.
  - **What the service does:** each call writes one `audit_log` row and one outbox notification, in the same transaction as the state change.
  - **Errors it raises:** 409 `INVALID_TRANSITION`, 423 (locked state or frozen row), 412 (stale version) and 404 (other tenant or project).
  - **`audit_log` is append-only:** a DB trigger rejects UPDATE, DELETE and TRUNCATE.

### TypeScript (`client/`)

- Next.js App Router, TypeScript strict, ESLint + Prettier, Vitest + Testing Library, Playwright for E2E.
- Data access goes through the Refine data provider and generated types in `client/src/contracts/`, which must never be edited by hand.
- AG Grid, TipTap, Monaco, Uppy and Xyflow are client components (`"use client"`, dynamic import with `ssr: false`).
- Tokens stay server-side (Auth.js session plus the `/api/proxy` route). Never store tokens in browser storage.
- The UI hides actions the user can't perform, but the backend is always authoritative.

### API

- Base `/api/v1`. **P** = `/projects/{project_id}` (documents, knowledge, SOW, pipeline). **W** = `/projects/{project_id}/workflows/{workflow_id}` (Workflow-level resources).
- Errors use problem+json; mutable resources use ETag/If-Match; long operations return 202 with a run object; commands that start work take an `Idempotency-Key` (TD §8.1).
- **`/api/v1/internal/*` is served only on the internal listener** (#219). `python -m sbam_api.serve` (the image's command) listens on the published port 8000 and on `SBAM_INTERNAL_PORT` (default 8001), which Compose never publishes. `InternalOnlyMiddleware` answers 404 to any `/internal/*` request that arrived on another port, so a new internal route is covered with no setting of its own. Service-to-service callers (tusd's hooks) use `http://sbam-api:8001/...` over `sbam_internal`. The route still checks its own credential (the hook secret) as well. An API started on the host with plain `uvicorn` has no internal listener, so its `/internal/*` routes answer 404.

### Tests

| Kind | Where | Runs |
|---|---|---|
| Unit / API / contract | `server/tests/{unit,api,contract}` | every PR |
| Temporal (incl. replay) | `server/tests/temporal` | every PR |
| Frontend components | `client/src/**/*.test.tsx` | every PR |
| E2E (E01–E20) | `client/e2e` | nightly + release |
| LLM golden sets | `server/tests/llm-golden` | on prompt/model change |
| Security / performance | `server/tests/{security,perf}` | nightly / release |

**Issue test cases are the minimum test set.** Every story issue has these sections:

- **Inputs and input validation**: what the code receives and the exact checks to enforce.
- **Outputs and output checks**: the contract and how it's verified.
- **Safety checks**: must-enforce security and data-integrity rules, as a checklist.
- **Edge cases.**
- **Test cases** table with IDs like `E4.2-T01`.

How to use them:

- Implement every listed test. Put the ID in the test name or docstring (e.g. `def test_e4_2_t02_oversize_rejected():`) so reviewers can trace it.
- `manual` tests (spikes, ops) are recorded in the PR description with their measured results.
- Tick the safety-check boxes in the issue as you implement them. Reviewers verify each one.
- Adding tests beyond the list is welcome. Removing or weakening a listed test needs a comment on the issue explaining why.

LLM-dependent tests run against the **mock LLM provider** in CI (issue E1.15). Fixtures (ISATVON 1.4 sample MS01.1, masters workbook, sample client documents, EICAR test file) live in `server/tests/fixtures` (issue E0.8).

### CI (GitHub Actions)

`.github/workflows/ci.yml` (issue E1.12, TD §20.4) runs on every PR and push to `dev`/`main`, on `v*` tags, and nightly. It has no path filters, so the required checks report on docs-only PRs too.

| Job | What it does | Required |
|---|---|---|
| `lint` | `make lint` (ruff, black, eslint, prettier) | yes |
| `types` | `make typecheck` (mypy --strict, tsc) | yes |
| `unit` | pytest `unit`, `contract`, `temporal` (incl. replay) + vitest | yes |
| `api` | pytest `tests/api` | yes |
| `contract-drift` | `make contracts-check` (in `contracts.yml`) | yes |
| `secret-scan` | gitleaks over the PR's commits (full history on push/nightly) | yes |
| `hadolint` | every `compose/docker/*.Dockerfile` | yes |
| `image-scan` | builds `sbam-api`, `sbam-worker`, `sbam-web`, `sbam-proxy`, `sbam-mock-api`, `sbam-toolchain`; Trivy fails on fixable CRITICAL; Syft SPDX SBOM; pushes `ghcr.io/<owner>/<image>:<sha>` + `:main` (or the tag) **only** on push to `main` or a `v*` tag | yes |
| `compose-smoke` | `make up` + `make test-int` + Keycloak login e2e with a generated `compose/.env.ci` (gitignored, random passwords); retries `make up` once. **Gated (E1.23)**: see below | yes (skipped counts as passing) |
| `playwright-smoke` | `pnpm --dir client e2e` | no |

Rules the pipeline keeps:
- `secret-scan` uses gitleaks' default rules plus the `sbam-secret-assignment` rule in the repo-root `.gitleaks.toml` (#1118), which catches 16+ character values assigned to `*SECRET`, `*TOKEN`, `*PASSWORD`, `*_KEY` and `*KEYS` names, such as `openssl rand -hex 32` output. Its allowlist covers only `change-me-*` placeholders, the dev-only `dev1:` sample and deliberate test fixtures; keep it that narrow.
- Every third-party action is pinned by commit SHA. The scanners (Trivy, Syft, gitleaks, hadolint) run as digest-pinned images, not actions.
- `GITHUB_TOKEN` is `contents: read`. Only `image-scan` gets `packages: write`, and only its push steps use it.
- PRs from forks get no secrets.
- The buildx cache is scoped per branch, so a PR can't overwrite `dev`/`main` layers.
- Integration tests skip when no stack is running, but fail under `CI=true`, so `compose-smoke` can't pass by skipping.
- `compose-smoke` takes 13–28 min, so `smoke-gate` (`scripts/ci-smoke-gate.sh`) decides when it runs: on every 10th merge to `dev`, on any `dev` merge that touches the stack (`compose/`, migrations, Dockerfiles, `Makefile`, `pyproject.toml`/`uv.lock`/`pnpm-lock.yaml`, `.github/`), on `main` and tags, nightly, and on demand (**Actions → ci → Run workflow**). A `dev` run that a newer push cancels while it waits leaves its changes to the next run, which judges everything since the last run that wasn't cancelled. PRs skip it. The run summary says why it ran or skipped. Run `make test-int` locally before you merge a change the gate wouldn't catch. The 5-minute Keycloak refresh e2e (`e2_5_t07`) runs only nightly and on manual runs (`E2E_SLOW=1`).

`dev` (the default branch) and `main` are protected with the same rules; the repo owner set them in the repository settings:

- 23 required status checks: `lint`, `types`, `unit`, `api`, `contract-drift`, `rbac-idor`, `secret-scan`, `bandit`, `dependency-audit`, `hadolint`, `temporal-replay`, `playwright-smoke`, `smoke-gate`, `compose-smoke`, and `image-scan (<name>)` for each of the nine images (`sbam-api`, `sbam-worker`, `sbam-web`, `sbam-mock-api`, `sbam-proxy`, `skill-runtime`, `sbam-llm-mock`, `sbam-toolchain`, `sbam-promptfoo`).
- Strict mode off (a branch need not be up to date with `dev` to merge), no required review, admins included (`enforce_admins`), no force-push, no deletion.
- The sandbox-runner checks are deliberately **not** required: they are path-filtered, so a required check would never report on most PRs.

Verify what is live (needs repository admin):

```bash
gh api repos/solutionsDigibull/BAM/branches/dev/protection -q '.required_status_checks.contexts'
```

---

## 6. Local development

**The whole application runs in Docker.** `make up` starts the complete `core` profile (TD §20): Postgres,
Keycloak, Temporal and its UI, Bifrost, ClamAV, tusd, sbam-api, the six workers, sbam-mock-api and sbam-web.
Services whose feature isn't built yet run as stubs with their final name, port and healthcheck (TD §20.3.6).
The stack is delivered by **#38 (Dockerfiles) and #39 (Compose)**, which come before every other issue that needs a
running service.

Prerequisites:
- Docker Desktop (WSL2 on Windows) or Docker Engine, with **at least 12 GB of memory for Docker** (32 GB machine recommended).
- make (on Windows use Git Bash or WSL2).
- For host-side work (tests, lint, editors): Python 3.12 + uv, Node 22 + pnpm. Run `make doctor` to check.
- Netbird client, for access to the dev VM and the CubeSandbox host.

```bash
cp compose/.env.example compose/.env      # set the passwords; leave OPENROUTER_API_KEY empty to use the mock LLM
make up                                   # core profile; first run ~5–10 min (image pulls + ClamAV signatures)
make ps                                   # every service should show "healthy"
make seed                                 # demo tenant/users + masters workbook (filled in as the features land)
make test                                 # unit + API + contract + Temporal tests: no Docker needed
make test-int                             # integration tests against the running stack (TD §19.3)
make logs s=sbam-api                      # follow one service's logs
make down                                 # stop (data kept);  make reset CONFIRM=yes = destroy volumes
```

| URL (local, default ports) | What |
|---|---|
| http://localhost:3000 | SBAM web (Admin login and FDE login) |
| http://localhost:8000/api/v1/docs | API (OpenAPI) |
| http://localhost:8000/health/ready | API readiness (db, storage, temporal, keycloak) and `prerequisites.runtime_registry` (`ok` / `missing`) |
| http://localhost:8080 | Keycloak admin (realm `bullm`) |
| http://localhost:8233 | Temporal UI |
| http://localhost:8025 | Mailpit: catches Keycloak invite and password emails (dev only) |
| http://localhost:3001 / :3002 | Langfuse / Grafana (profile `obs`) |

**A fresh stack must load the skill-runtime registry before any build (#925).** Every Sub-Skill build pins the active
registry's image digest. Until `make runtime-registry` (or `make runtime-registry-load` for an image that is already built)
has run, `/health/ready` shows `"runtime_registry": "missing"`, and Generate and Rebuild answer 409 with the fix instead of
starting builds that would all end in BUILD_ERROR. See [builds-recovery](runbooks/builds-recovery.md).

**When to rebuild images (#804).** `make up` runs the `dev` image targets with `server/` and `client/` bind-mounted,
so a code change needs **no rebuild and no `make up`**: the API reloads itself, the workers restart on a changed
`.py` file, and `next dev` reloads the web app. Run `make up` (it always passes `--build`) only after a change to a
lockfile (`server/uv.lock`, `client/pnpm-lock.yaml`), a Dockerfile, a compose file or a database migration (the
`api-migrate` service applies it on `make up`). To rebuild one service only, for example:
`docker compose --env-file compose/.env -f compose/compose.yaml -f compose/compose.override.yaml up -d --build sbam-api`.
In the `dev` stages the dependencies are installed before any source is copied, so a rebuild after a code-only change
takes seconds; keep it that way (no `chown -R` of `node_modules` or `/opt/venv`: it took up to 48 minutes).
The web container keeps `node_modules` in a Docker volume that Docker fills only once; the one-shot `web-deps` service
refreshes it from the image whenever `client/pnpm-lock.yaml` changed (#817), so a `make up` after a lockfile change
needs no `docker volume rm`.
The `keycloak-seed` job (about 60 Keycloak calls, 3 to 8 minutes) skips itself when the seed script, `SEED_USER_PASSWORD`,
`KEYCLOAK_ADMIN_CLIENT_SECRET` and `API_PORT` are unchanged since the last run (a fingerprint in the realm, #828). If you
changed a seeded user by hand in Keycloak and want it reset, run it with `SEED_FORCE=1` (for example
`docker compose ... run --rm -e SEED_FORCE=1 keycloak-seed`).

**Calling the API from its docs.** On http://localhost:8000/api/v1/docs click **Authorize**, then
**Authorize** again in the dialog (leave `client_secret` empty). Sign in as a seeded user (`admin-a`, `fde-a1`, …,
password `SEED_USER_PASSWORD`). "Try it out" then calls the API as that user, with the same RBAC as the web app.
The public client `sbam-swagger` (PKCE) is created only by the dev seed (`compose/keycloak/seed.sh`), and a
deployed environment publishes no docs (A-15). Writes still need their headers: `If-Match` on PATCH,
`Idempotency-Key` on start commands.

If a port is already in use on your machine, change it in `compose/.env` (`API_PORT`, `WEB_PORT`, …).
Code changes reload automatically: `compose.override.yaml` mounts `server/` and `client/` into the containers.
The API reloads (`uvicorn --reload`), the web app hot-reloads (`next dev`), and every worker restarts when a `.py`
file under `server/` changes (watchfiles; each worker imports all of `sbam_workers`, so all of them restart).
No `docker compose restart` needed. `docker compose logs -f worker-<queue>` shows the restart.

**Where configuration lives.** `compose/.env` configures the Docker stack. `server/.env` is only needed if you run the
API on the host (`uv run uvicorn sbam_api.main:create_app --factory`) against the Compose services; point it at
`localhost` and the published ports. Neither file is committed.

**Adding your service.** If your issue owns a service (tusd, ClamAV wiring, Bifrost aliases, a worker, …), replace
only that service's block in `compose/compose.yaml` and its folder under `compose/`. Keep its name, port and
healthcheck, and never touch other services' blocks.

The CubeSandbox host isn't available on laptops. Use the `sandbox-local` profile (non-certifying local-docker runner). Certification only happens on the real CubeSandbox host.

---

## 7. Getting help and changing the plan

- **Questions about an issue:** comment on the issue and mention the epic owner or stream lead.
- **The spec seems wrong or something is missing:** comment on the issue. If it's a design decision, open an ADR PR (`docs/adr/`, see [adr/README.md](adr/README.md)) and link it.
- **New work discovered:** open a new story under the right epic. Use the title format `[E<epic>.<n>] …`, add labels (type, area, stream, priority, phase, size), a milestone, acceptance criteria and **Blocked by**.
- **Out-of-scope ideas:** add them to the `Future` milestone with the `future` label.
