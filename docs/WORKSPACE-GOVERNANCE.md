# Workspace governance — one canonical BAM, no fragmentation

This repository accumulated fragmented implementations because many agent sessions created
long-lived worktrees and external working directories that outlived their task and were never
retired. This document is the durable rule set that prevents recurrence. It complements
`AGENTS.md` (the per-issue dev workflow); where they overlap, AGENTS.md governs day-to-day issue work
and this file governs workspace lifecycle, consolidation and cleanup.

## 1. The canonical workspace is authoritative

- The **only** permanent BAM development workspace is `/home/Fool/Arch - Work/BAM` (the main checkout).
- All work converges into a branch of that checkout. No other directory is a permanent BAM repo.
- Git **branches and bundles inside this one `.git`** are the preservation mechanism for historical and
  in-flight work. Many branches are normal and fine; they are history, not fragmentation. The
  fragmentation to avoid is *extra working directories* (worktrees and external clones), not refs.

## 2. Temporary workspace lifecycle (every worktree / scratch dir)

A temporary workspace is legitimate only with all four of:
1. **Purpose** — one task/issue, stated.
2. **Owner** — one session, recorded.
3. **Integration path** — the branch it will merge/cherry-pick into (always the canonical line).
4. **Retirement condition** — when it is removed (e.g. "when its branch is integrated or superseded").

Rules:
- One task = one branch = at most one worktree. Create worktrees under a single predictable root
  (`.codex/worktrees/` or `bam-work/`), never as new top-level `~/bam-*` or `Arch - Work/bam-*` repos.
- When the task is integrated or abandoned, **prune the worktree the same day** with
  `git worktree remove <path>` (keeps the branch). Do not leave idle worktrees carrying 1–2 GB of
  regenerable `node_modules`/`.venv`/`.next`.
- Scratch, evidence and report output goes **outside the checkout** (e.g. `consolidation-scratch/`,
  `Arch - Work/BAM-archive/`), never committed as 100k-line doc dumps. Only authoritative, concise
  knowledge enters `docs/`.

## 3. Branch lifecycle

- Branch from fresh `upstream/dev` (or the current integration line); integrate as one small reviewed change.
- A branch whose commits are already patch-equivalent at the integration head (`git cherry <head> <branch>`
  shows no `+`) is **integrated** — prune its worktree; the branch may be deleted once no worktree needs it.
- Deliberately-shelved work is a `parked/*` branch with a one-line reason, not an external directory copy.

## 4. Integration checkpoints & verification

- Integrate in dependency-aware batches; each batch: review → verify → recoverable commit → record.
- Tag a recoverable baseline before a batch (e.g. `consolidation-baseline-YYYYMMDD`).
- **Verification envelope on this host:** unit/api/contract pytest, the PG security gate
  (`scripts/ci/pg_security_gate.sh`; the disposable fixture runs `--network none`, unix-socket only, so it
  works on kernels lacking docker bridge/veth), and client `pnpm lint/typecheck/test/build`. The full
  multi-container real-stack, browser/e2e, and CubeSandbox KVM need bridge networking and **cannot run on
  a host without it** — defer and report them as environment-blocked, never as "passed."
- The implementing session is never the sole acceptor. Independent verification + Opus review for
  significant changes. Record the exact commit + environment for each verification result.

## 5. Agent coordination

- Sessions coordinate over Imbo. On a single account, address a sibling session as `<account-id>/<session>`
  (e.g. `11270840/ba0193`); the MCP `send` tool is for contacts/groups, the `imbo` CLI for own sessions.
- One principal/reviewer (Opus) orchestrates; lower-cost sessions do reading, running and routine edits.
- **Only one session mutates the working tree at a time.** Read-only git (log/show/diff/cherry) may run
  concurrently. Never let two sessions edit overlapping files without explicit coordination.

## 6. Cleanup discipline

- Removal must be evidence-backed: prove no uncommitted unique work, no active process/service dependency,
  and no config reference before deleting. Worktree pruning is safe (branch preserved). Regenerable
  artifacts (`node_modules`, `.venv`, `.next`, extracted toolchains, full upstream clones) are retirable.
- Preserve: historical evidence/reports (`BAM-archive/`, recovery bundles), and operational secrets
  (e.g. the host `.env`). Required operational storage and verified recovery backups may live outside the
  checkout **with a stated justification**; nothing else should.
- Use the right tool per artifact (`git worktree remove`, `git branch -d`, targeted `rm`). Never blanket
  `rm -rf` broad `~/bam-*`/`BAM*` globs.

## 7. Durable record

The consolidation ledger (`docs/implementation/CONSOLIDATION-LEDGER.md`) and the implementation register
are the resumable memory. Record dispositions, decisions, integrations, verification evidence and cleanup
there so future sessions do not re-investigate history. Keep them concise and accurate.
