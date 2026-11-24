# Handoff: prateekh-spec's issue queue, 2026-11-24

From prateekh-spec, for the teammate taking over. Everything below was checked against GitHub on 2026-11-24 (`dev` @ `d33de4a9`). **No PRs are open and no code is uncommitted**, so you start clean.

## 1. What's done (merged into `dev`)

| Issue | What | PRs |
|---|---|---|
| #972 MUI-9 | Admin + Admin Masters in the FDE Workbench look | #973, #975, #981, #1004 (#987 folded into #1004) |
| #784 | Rules Engine, Add files, Add templates, Import agents; server-side xlsx parse | #971, #977, #978, #984, #985, #986 |
| #135 E15.1 | Stack e2e E01–E10: E09 knowledge, E10 SOW, retargeted to the workbench | #509, #516, #1006 (mock LLM `sbam-sow` mode), #1007 |
| #795 | Keycloak hardening, all 19 items (done, split out or declined) | #983, #1034, #1039, #1041, #1042, #1043; ADR 0045 |
| #1038 | Keycloak event alerts (Grafana rules + counters) | #1047 |
| #199, #219, #885, #979 | StatusBadge enums, the internal listener, the Cognee spike, the incremental cognify pin | #976, #974, #980, #982 |

## 2. Your queue (all assigned to prateekh-spec, `status:in-progress`)

I took over #433, #440 and #419 from Manish (no activity since 2026-10-29). I took over #127, #545, #575 and #625 from Harish: they're outside his current goal. Each issue has a takeover comment. Reassign them to yourself (`gh issue edit N -R solutionsDigibull/BAM --remove-assignee prateekh-spec --add-assignee <you>`).

| # | Issue | State | First step |
|---|---|---|---|
| 1 | **#433** [Audit A-07] Split DB owner/runtime roles, protect `audit_log` | Plan posted on the issue. **No code yet.** The builder session was asked for a PR split but hadn't answered. | Follow the plan comment: PR1 `sbam_owner` (DDL, migrations) + `sbam_app` (DML only; the API/workers connect as it). PR2 `REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM sbam_app` + frozen triggers on every `is_frozen` table, with tests that prove `sbam_app` can't UPDATE/DELETE `audit_log` or `DISABLE TRIGGER`. One reversible migration, generated last. Hot files: `compose/postgres/init.sh` (D2), the audit module (D3), `migrations/env.py` (D1). |
| 2 | **#440** [Audit A-06] Postgres RLS for tenant isolation | Not started. Needs #433's `sbam_app`. | Today tenant isolation is only `TenantScopedRepository`, with 0 RLS policies. Cross-tenant tests must prove the **database** refuses; keep the 404 rule. |
| 3 | **#419** LLM cache: de-duplicate concurrent identical calls | Not started | Mock LLM only. |
| 4 | **#575** [E12.4c] Publish sbam-toolchain, use the sidecar | **Partly done:** #577 and #583 merged (2026-10-30). | Read those two PRs, then tick or finish what's left. GHCR publishing needs a release run: comment that prerequisite if you hit it. |
| 5 | **#625** [Bug] Generated code runs in the harness's process | **Partly done:** #968 merged (the forgery test, ADR 0043). | Check what's left after #968. Anything needing a KVM CubeSandbox host gets written, marked integration, and skipped with the missing variable named. Related: #967 (second uid, blocked by #122). |
| 6 | **#127** [E13.6] Promptfoo suite builder + runner + grid badges | **Mostly done:** #891, #918 and #963 merged; #901 closed unmerged. | Audit the issue's acceptance criteria against those PRs, and build only real gaps. UI changes need light/dark screenshots at 1440 and 390. |
| 7 | **#545** [E13.5b] Sandbox wiring for the mock API | **Partly done:** #965 merged (run-id headers). | Same: audit, then finish the gap. |

**#433 and #440 are the real open security work. For #127, #545, #575 and #625, start with an audit: they may only need ticks and a closing PR.**

## 3. Waiting on others (nothing to code)

| Issue | Blocked on | What's posted |
|---|---|---|
| #357 nightly CI never runs | A **repo admin** (we have WRITE only) | `gh repo edit solutionsDigibull/BAM --default-branch dev`. Then check the first scheduled run (02:17 UTC) and merge the doc wording on the local branch `357-default-branch-dev`. |
| #205 prove that CI gates block merges | A **repo admin** to enable branch protection | An up-to-date `gh api -X PUT …/branches/dev/protection` command with the 23 real check names, in the issue comment of 2026-11-23. **`DEVELOPER_GUIDE.md` §5 is out of date.** After protection is on: 3 throwaway draft PRs (lint, contract drift, fake key). |
| #138 performance tests | The **perf VM** | All the code is merged (#1014, #1022, #1040). Left: the T03/T04 release run on the VM (it needs a runtime registry and a pipeline at WAIT_GENERATE). Laptop report: `docs/perf/2026-11-23-laptop.md`. |

## 4. How we worked (keep these rules)

- **PRs go to `dev`**, never `main`. Branch `<issue>-<slug>` from fresh `origin/dev`. Split big issues into PRs of ≤400 lines (contracts → backend → UI): each says "Part of #N", and the last says "Closes #N".
- **Merging:** merge your own PR yourself only when **every** check is green (re-run a cancelled job or a known flake at most twice), every checkbox is ticked, and GitHub says MERGEABLE. Squash-merge, then delete the branch. Never merge someone else's PR, never admin-merge, never force-push.
- **Issues close through the PR** (`close-issues.yml` handles `Closes #N` on merges into `dev`). Never close an issue by hand.
- **Never read or edit `.env`.** For a command that needs a secret, put it in a script that reads the value into a shell variable without printing it, and run it yourself.
- **Before merging a migration**, re-check that there's a single alembic head against the latest `dev`.
- **Checks to run like CI:**
  - full `cd server && uv run mypy`;
  - `ruff`, `black --check`;
  - pytest on the touched areas plus `tests/security`;
  - client `pnpm lint`, `prettier --check .`, tsc and vitest;
  - an `rbac_matrix.yaml` row for every new route.
- **Off-limits (Harish's active goal):** #136 #145 #711 #716 #670 #129 #130 #297 #914 #827. His local Claude session is `bam-a6` (it never replied to coordination messages). Chaithanya, Manish and Likith have their own assigned issues.

## 5. Gotchas

**CI**
- `compose-smoke` (the full-stack e2e) is **skipped on PRs by design**. It runs on `dev` pushes that touch the stack, every 10th merge, and nightly (once #357 lands). Run stack e2e locally before merging stack-level changes.
- Known flakes: `playwright-smoke` gets *cancelled* by the runner, and `knowledge-explorer` and `admin-masters e3_10_t01` fail now and then. Re-run once.
- After a squash merge, the next PR in a chain often shows CONFLICTING while `git merge-tree --write-tree` is clean. Merge `origin/dev` into the branch (no rebase or force). For a stacked PR whose files `dev` now holds at the parent's tip, resolve to the child's version.

**Local stack**
- No `make`: use `docker compose --env-file compose/.env -f compose/compose.yaml -f compose/compose.override.yaml …`. Ports: API `127.0.0.1:8082`, Postgres `5433`, web `3000`. Integration tests need `API_PORT=8082 POSTGRES_PORT=5433`, or they silently skip.
- **The local Bifrost routes to real OpenRouter**, not the mock, so local SOW and knowledge runs cost money. Cognee's spend is mostly **not** in `llm_calls`. The perf T05 knowledge stage runs only with `-e KNOWLEDGE=1`, for exactly this reason.
- **Local DB migrations get stuck on renumbered revisions.** On 2026-11-23 the DB was stamped `0062_master_lists`, which is now `0065`. Repair forward without dropping data, using `docker exec -w /app/server sbam-sbam-api-1 python -m sbam_api.db.migrate …`:
  1. `stamp --purge <last real revision>`
  2. `upgrade <before the renamed one>`
  3. `stamp <renamed>`
  4. `upgrade head`
- The Temporal namespace is `sbam`, not `default`. There's no Temporal CLI in the containers; use the Python client from `server/` with `namespace="sbam"`.

**Windows-only test failures** (they also fail on `dev`; CI on Linux passes):
- `test_e16_3_deploy` (14 failures, the D:\ mount path)
- `test_e1_15_t07` (the exec bit)
- `test_e15_3_*` (a local StorageBackend 503)
- 12 mypy errors (`resource`, `signal`, `os.getuid`)

## 6. Cleanup you can do

- **Remote branches whose PRs are merged** and can be deleted: `138-perf-queued-stage`, `795-c-realm-tokens`, `972-masters-grid`, and `219-internal-listener`, which I recreated by mistake; it has no diff against `dev`. Harish's merged branches (`127-*`, `545-*`, `575-*`, `625-forgery-audit`) are his to delete.
- **Local branches only:**
  - `135c-e2e-knowledge-sow-old` is an old draft, safe to drop.
  - `357-default-branch-dev` is needed for #357.
- **Local DB test data:** `perf-138-*` and `e2e-*` projects. `perf-138-t05b` has a knowledge version stuck at BUILDING, because I cancelled that run to cap spend. Archive them with `tests/perf/seed/perf_seed.py --prefix <p> --cleanup`, which needs the DB DSN in your shell.

## 7. Useful commands

```bash
gh issue list -R solutionsDigibull/BAM --assignee <you> --state open
gh pr checks <N> -R solutionsDigibull/BAM
uv run scripts/unblocked_issues.py --lane D1        # an issue counts as blocked until its blocker is CLOSED
gh pr merge <N> -R solutionsDigibull/BAM --squash && git push origin --delete <branch>
```
