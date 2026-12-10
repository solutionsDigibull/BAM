# Issue closeout, 2026-11-23

Seven issues were audited against the code and tests on `dev` (the audit comments are on each issue). Every acceptance
criterion that can be met without a CubeSandbox host or a real model is covered by merged code. This PR carries the
evidence and closes them through the normal `Closes #N` path.

| Issue | What it asked | Evidence on `dev` |
|---|---|---|
| #131 E14.3 certification reuse | An unchanged Sub-Skill reuses its certificate | PRs #655 (reuse key and decision), #969 (`certifications.reused_from_id`, manifest view `reused_from`), #989 (the `reuse_certifications` activity, tamper refusal, audit row, ADR 0044); tests E14.3-T01..T07 |
| #638 E13.6c Promptfoo rubric grader | Sidecar grader, `sbam-rubric` alias | #639, #643, #644, #961 (T07: promptfoo exits 1 without results), #963 (a stored `llm_rubric` reaches the grader); ADR 0024 |
| #526 E13.6b Wire the Promptfoo run | Stage, run, result storage, badge | #525, #527, #528, #579, #636, #637, #646, #961, #963 |
| #713 UI-3 Step 2 | SOW screen in the workbench | `scope-host.tsx` mounts the SOW screen (versions, diff, impact, citations, export, approve); `test_713_*`, `sow-screen.test.tsx` |
| #714 UI-4 Step 3 | ISATVON grid in the workbench | `grid-host.tsx` mounts the grid (edit with If-Match, validate, export, regenerate, delete, Generate); `test_714_*` |
| #719 UI-0 Entry flow | FDE login, landing, goal screen | `test_719_*` (login), `projects-landing.test.tsx`, `goal.test.ts` |
| #729 Enterprise Assistant LLM | A decision and design | ADR 0034 (PR #876): option 2, alias `sbam-assistant`, cited answers or a decline. Implementation is a follow-up |

## Known leftovers (not blockers for closing)

- #131: the certification tree marker in the UI belongs to #134. The API already exposes `ManifestView.reused_from`.
- #638 and #526: a live CubeSandbox run is #127's T02 integration (needs the KVM host, #122).
- #729: `POST /projects/{id}/assistant/answer` is the contract gap recorded in ADR 0034, to be built in its own issue.
