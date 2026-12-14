# Upstream lineage divergence (canonical `ef9769a3` vs `origin/main` `da6a91c6`)

Nothing was merged, rebased, pushed or overwritten. This is the verified analysis and the safe plan.
Measured 2026-12-07 with read-only git (`merge-base`, `rev-list`, `merge-tree --write-tree`, `diff`).

## Shape

* Common ancestor `026e5e73` (#1418). Canonical has **5** commits since, `origin/main` has **13**.
* **`claude/integration-local` contains canonical** (232 ahead, 0 behind) and does **not** contain any
  `origin/main` commit.
* Both sides changed 16 files; a straight merge of `origin/main` into integration conflicts in **7**
  paths: `client/package.json`, `client/pnpm-lock.yaml`, `client/pnpm-workspace.yaml`,
  `docs/adr/README.md`, `server/api/sbam_api/identity/models.py`,
  `server/api/sbam_api/projects/models.py`, `server/tests/unit/test_project_membership_integrity_postgres.py`.

## What the 13 `origin/main` commits actually are

| Commit | What | Relation to canonical | Applies to integration alone |
|---|---|---|---|
| `2a1b27d6` DB02 tenant-consistent membership (#7) | migration `0083_project_member_scope…` + models + tests | **patch-identical** to canonical `2a33ef20` (#1422): 0 differing changed lines of 497 | skip: duplicate |
| `94455a53` safe email headers (#1391/#9) | contracts validation | **patch-identical** to canonical `29e1887e` (#1393): 0 of 82 | skip: duplicate |
| `ec31f910` DOMPurify (#11) | dependency-audit fix | **different fix** from canonical `e7a81ca6` (#1424): 417 differing lines | clean, but needs a decision (two fixes for one advisory) |
| `da6a91c6` Local BAM on the shared CubeSandbox host (#15) | gateway evidence, mock control, template channels (≈10 k lines, 143 files, sandbox workers) | independent | **1 conflict** |
| `ddcfd93b` secret-scan CI (#16) | CI allowlist | independent | clean |
| `33eb41ca` actions group (#1) | CI dependency bump | independent | clean |
| `795c956d` uv 0.12→0.13 in compose/docker (#14) | image tool bump | independent | clean (re-pin digest) |
| `dddfc06f` uv-build, `68a20bd2` types-openpyxl | server dev deps | independent | clean |
| `cbd3d126` python group, 12 updates (#3) | server runtime deps | independent | clean, **needs the full server gate** |
| `df9bf556` `@ant-design/icons` 5→6 (#5) | client major | independent | clean, **needs client build + browser check** |
| `4b805c4a` `motion` 12→14 (#4) | client major | independent | **1 conflict** |
| `5355d7e3` node group, 28 updates (#10) | client deps | independent | **2 conflicts** |

So the "divergence" is two duplicated functional changes (different SHAs, identical content), one
duplicated advisory fix (different content), the CubeSandbox host work, and nine dependency/CI bumps.
The 7 merge conflicts come from the duplicates meeting integration's own reworked models (M2 composite
foreign keys, 0097) and from the client dependency files.

## Safe plan (not executed: each step needs its own gate run)

1. Work on a NEW branch `claude/upstream-reconcile` from integration; never rewrite either history.
2. Do **not** merge `origin/main` wholesale. Skip the two patch-identical duplicates.
3. Cherry-pick the clean CI/infra commits first (`ddcfd93b`, `33eb41ca`, `795c956d`); run `make check`.
4. Resolve the DOMPurify decision explicitly: keep canonical `e7a81ca6`, drop `ec31f910` unless
   `pnpm audit` still fails on integration (test it, do not assume).
5. Bring in `da6a91c6` (CubeSandbox host) with its one conflict resolved by hand; run the sandbox suites.
6. Apply each dependency bump on its own commit with its own gate: python group (full server regression),
   `@ant-design/icons` 6 and `motion` 14 (client build, vitest, and the real-browser journeys), node group.
7. Only then compare against `origin/main` once more and decide the publication path with the maintainers.
   Canonical vs `origin/main` ownership (the fork `manishp-wk/BAM` re-created canonical PRs as #7/#9) is a
   policy decision, not a technical one.
