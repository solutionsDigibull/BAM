# Workspace governance: one canonical BAM, nothing permanent outside it

Rewritten 2026-12-10 after the second consolidation. It supersedes the 2026-12-09 version, which told
agents to put scratch and evidence *outside* the checkout. That scattered lab, archive, environment and scratch
directories across the home folder, which is the fragmentation this file prevents.
`AGENTS.md` governs day-to-day issue work; this file governs where things live and how long they live.

## 1. The one location

`~/Arch - Work/BAM/` is the only permanent BAM location. Everything BAM-related is in one of four places inside it:

| Place | In Git? | Holds | Lifecycle |
|---|---|---|---|
| the tracked tree (`server/`, `client/`, `compose/`, `scripts/`, `docs/`) | yes | source, configuration templates, docs, ADRs, runbooks | normal review |
| `.workspace/recovery/` | no | git bundles, patches, source snapshots, manifests (the only recovery store) | kept; indexed in `MANIFEST.md` |
| `.workspace/evidence/` | no | run logs, gate results, benchmark and review evidence, historical inputs | kept; summarised into `docs/` when it becomes a decision |
| `.workspace/state/` (mode 0700) | no | secrets, private keys, `.env` files, database dumps | kept; never copied into Git, logs or reports |
| `.workspace/tmp/<purpose>-<ts>/` | no | scratch, throwaway checkouts, generated output | **expires** (see 3) |
| `.claude/worktrees/<issue>-<slug>/` | no | the one worktree for one issue | removed when the branch is integrated (see 3) |

`.workspace/` is gitignored and mode 0700. **Never run `git clean -x` or `-X` in the canonical checkout**: it deletes
`.workspace/`. `.claude/hooks/guard-workspace.mjs` blocks it for Claude sessions; other agents must obey it by rule.

## 2. What is forbidden

- A new `bam*`, `sbam*`, `BAM-*`, `*-hosting-lab`, `cubesandbox-*` or `consolidation-*` directory anywhere outside the
  canonical workspace (home directory, `Arch - Work/`, `Downloads/`, `/tmp`, `/dev/shm`). This includes archives,
  "labs", evaluation directories and env-file directories.
- A second checkout or clone of BAM. Use a worktree under a sanctioned root.
- A worktree outside `.claude/worktrees/` or `.workspace/tmp/`.
- Secrets, private keys, database dumps or `.env` files in Git, in `docs/`, in an issue or PR, or in any agent report.
  They live in `.workspace/state/` and are referred to by path and variable *name* only.
- Output-only directories (logs, reports, evidence) outside `.workspace/evidence/`.

Tools that insist on their own home (for example a Codex desktop worktree under `~/.codex/`) must point their
workspace at a sanctioned root; if one cannot, its checkout is a temporary workspace with a lifecycle and is
reported by `make workspace-audit` until it is retired.

## 3. Temporary workspaces: explicit lifecycle, automatic cleanup

A temporary workspace has all four of: a **purpose**, an **owner**, an **integration path** (the branch it merges
into, always the canonical line) and a **retirement condition**.

- Scratch: `scripts/ops/workspace.sh new-tmp <purpose> [ttl_hours]` creates `.workspace/tmp/<purpose>-<ts>/` with a
  `.lifecycle` record (owner, created, expires). Default TTL is 24 hours. Anything in `.workspace/tmp/` without a
  record is a violation.
- Worktrees: one task = one branch = at most one worktree, under `.claude/worktrees/` (or `.workspace/tmp/` with a TTL).
  Remove it the day the branch is integrated (`git worktree remove`; never `rm -rf` a registered worktree).
- **Automatic cleanup:** `scripts/ops/workspace.sh reap --apply` runs daily from a systemd user timer
  (`scripts/ops/systemd/`). It removes expired scratch and integrated, clean-enough, idle worktrees (idle 24 h, HEAD
  contained in `origin/dev`, `upstream/dev` or `origin/main`) under the sanctioned roots only, and prunes dead registry
  entries. It never touches anything outside the sanctioned roots and never fetches.
- Install/refresh the timer: `install -m 755 scripts/ops/workspace.sh .workspace/bin/workspace.sh && cp scripts/ops/systemd/bam-workspace-reap.* ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now bam-workspace-reap.timer`.
  The timer runs the copy in `.workspace/bin/` so it keeps working while the checked-out branch changes; refresh the copy when the script changes.
- **Preserve before remove, always:** a detached HEAD gets an `archive/wt-<name>` tag; staged, unstaged and untracked
  changes are saved under `.workspace/recovery/snapshots/reaped-*`. Committed work is safe in the branch refs.
- Run `make workspace-audit` at the start and end of any consolidation or long agent session. It fails while a
  violation exists. Reap with `make workspace-reap` (dry run) or `make workspace-reap APPLY=1`.

### Scheduled agent automations

A recurring agent automation (for example under `~/.codex/automations/`) that works on BAM must carry a bound
(`COUNT=` or `UNTIL=` in its `rrule`) and a stop condition in its prompt (for example "stop when PR N is merged").
When its goal is reached it is set to `status = "PAUSED"`, not left active. `workspace.sh audit` flags any ACTIVE
BAM automation without `COUNT`/`UNTIL`. Its worktree must be under `.claude/worktrees/` or `.workspace/tmp/`.

## 4. Recovery

- All recovery material is in `.workspace/recovery/` (`MANIFEST.md` lists every item, its origin and its verification).
- Bundle heads are also pinned as refs under `refs/recovery/<bundle>/*` in the canonical `.git`, so `git gc` cannot
  drop objects that only a bundle used to reach. Do not delete `refs/recovery/*`.
- Retired or superseded branches are kept as branch refs, tags (`archive/*`) or `parked/*` branches with a one-line
  reason, never as directory copies.

## 5. Integration (unchanged principles)

- Branch from the current integration line; integrate as small reviewed changes; record the verification with the
  exact commit and environment. Environment-blocked checks (multi-container stack, browser e2e, CubeSandbox KVM on a
  host without bridge networking) are reported as blocked, never as passed.
- The implementing session is never the sole acceptor. Only one session mutates a working tree at a time.
- Parked deliverables are branches (`parked/*`), described in `docs/implementation/PARKED-DELIVERABLES.md`.

## 6. Agent coordination

- Sessions coordinate over Imbo; `.workspace/evidence/` is where shared run output goes, and a finding that matters
  is promoted into `docs/`.
- Agents that cannot honour these rules (no hook support) are still bound by them; `make workspace-audit` is how a
  breach is found.
