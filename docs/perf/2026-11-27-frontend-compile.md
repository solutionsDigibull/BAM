# Frontend compile-time & client findings (Brain-led, 2026-11-27)

> User: "frontend takes ~5 min to compile even in localhost." Secure solution + adversarial testing
> required. Client: Next 16 (App Router) + Refine + antd, TypeScript strict, pnpm. `dev@6737403d`.
> Evidence: Builder sheets F1.1/F1.2 (raw in /tmp/f1out/).

## 5-minute compile: NOT reproduced

Native on this box: `next dev` ready in ~220 ms, first compile of `/login-fde` 3.3 s, full `pnpm build` ~20 s (single runs). The heavy authenticated routes (workbench, SOW, ISATVON grid) were never measured. Likely cause is host RAM/swap pressure from the ~6.5 GiB `make up` stack (this box had ~4.4 GiB already in swap) - UNCONFIRMED, pending the user's `docker stats --no-stream` + `free -h` taken during a slow compile.

## Candidate causes below (unverified; ranked before measurement)

> Shipped: #1229 adds `optimizePackageImports` only (~0.7 s of a 20 s build, one run, within noise). FE-2 was deliberately NOT changed: an existing test pins the dev cache off for #719.

| ID | Sev | Finding | Evidence | Fix (needs D1 review: next.config/package are D1-owned) |
|---|---|---|---|---|
| FE-2 | High | **Turbopack dev FS cache DISABLED** (`turbopackFileSystemCacheForDev: false`) as a **Windows/Docker** bind-mount workaround (#719). Pointless on native Linux; forces full recompiles ("recompiles after every request") | `next.config.ts` | Gate the flag by platform/env so Linux keeps the cache; only disable for the Windows/Docker dev path |
| FE-3 | High | **Barrel imports** of `antd` (63 sites), `@ant-design/icons` (16), `@tabler/icons-react` (12 — one file imports ~50 icons in one statement). No `experimental.optimizePackageImports` configured | grep | Add `optimizePackageImports` for the heavy barrels (antd + both icon libs may be default in Next16 — verify; tabler/ag-grid/xyflow/tiptap are not) |
| FE-4 | Med | **Monaco imported eagerly** in `src/workbench/steps/Step3.tsx` (`import Editor, {DiffEditor} from '@monaco-editor/react'`) while ag-grid/tiptap/react-flow/knowledge-explorer are ALREADY `next/dynamic` + `ssr:false` | grep | Lazy-load Monaco the same way (dynamic, ssr:false) |
| FE-1 | Blocker | **`.next/` is root-owned** (Docker leftover), not writable by the dev user → a local `next build/dev` as the user fails to write output | `ls -ld .next` = root:root | Remove/chown `.next` (needs sudo — user action), add to a cleanup target |

## Security / correctness findings (user asked to catch these)

| ID | Sev | Finding | Evidence | Fix |
|---|---|---|---|---|
| FE-5 | Chore | **chore: silence pnpm 11 warning.** The warning came from the global pnpm 11 handing off to the pinned 10.33.2. The pins (`dompurify`, `path-to-regexp@>=8<8.4.0`, `qs`) ARE enforced under 10.33.2 (removing them fails `--frozen-lockfile` with ERR_PNPM_LOCKFILE_CONFIG_MISMATCH). Not a security gap | pnpm warn at F1.2; scratch test in #1230 | Shipped as #1231: overrides moved to `client/pnpm-workspace.yaml`, future-proofing for pnpm 11 |
| FE-6 | Env | Node **26.13.1** installed vs required **22** (`.nvmrc`, `engines: >=22 <23`) | `node -v` | Use Node 22 locally (nvm); skews build timings until fixed |

## Already good (do NOT touch)
- Heavy components are already lazy-loaded `ssr:false`: IsatvonGrid/IoView (ag-grid), GateEditor,
  knowledge Explorer, SowEditor (tiptap). Only Monaco is inconsistent (FE-4).
- CSP nonce via `src/proxy.ts`/`src/lib/csp.ts`; static security headers in next.config; `output: standalone`.

## Open questions (blocking the fix approach)
1. **How is the frontend run** — the Docker `web` container (`make up`, 2.1 GiB, root-owned `.next`) or
   native `next dev`? This decides whether FE-2's cache gate targets Docker-Linux or the host.
2. **Baseline browser target** — none defined. Proposal below.
3. OK to fix the root-owned `.next` (sudo)?

## Modern Web Guidance
- Already installed (skills-lock.json v2 pins `modern-web-guidance` @ GoogleChrome). CLI: search / list /
  retrieve / legacy-scan. `legacy-scan src` running (F2.1) for the existing-code audit the user asked for.
- Baseline target: **proposed "Baseline 2024"** (internal FDE/admin tool, evergreen browsers, React 19 /
  Next 16); fallback "Baseline Widely available" if broader support is wanted. **Awaiting user confirmation
  before writing it to AGENTS.md.** volatile-feature and origin-trial guidance left OFF.
- legacy-scan src (F2.1): 5 findings, all in `src/workbench/`, all minor:
  - `js` toSorted family x3: `RagScreens.tsx:125,282` are false positives (spread of Map/Set reduce);
    `UploadPanes.tsx:304` `[...failed].sort()` is real → `toSorted`. **Overlaps worktree 1128-tosorted;
    do NOT duplicate — coordinate.**
  - `switch` `Step3.tsx:235` `<input type=checkbox role=switch>` → native `switch` attr. **Gated on
    Baseline: only adopt if target ≥ the engines that ship it (new); skip under "Widely available".**
  - `autofill-sign-in-form` `ConnectionsPanel.tsx:67`: a connection-secret field (not app sign-in);
    likely wants `autocomplete="off"`/`new-password` to stop browser autofill. 1-line check.

## Proposed implementation slices (superseded: see the shipped note above) (each its own small PR, D1-reviewed)
- **FE-A (compile, the 80% win):** next.config — re-enable Turbopack dev cache by default, gate it OFF
  only via an env flag set in the Windows/Docker path; add `optimizePackageImports` for non-default
  heavy barrels; lazy-load Monaco (`Step3.tsx`) with dynamic+ssr:false.
- **FE-B (security):** move `pnpm.overrides` → `pnpm-workspace.yaml`; re-lock; verify resolved pins.
- **FE-C (MWG minor, low priority):** autofill autocomplete + native switch (if Baseline allows);
  toSorted left to 1128-tosorted.
- Each slice: security review + adversarial break-and-fix before merge.
