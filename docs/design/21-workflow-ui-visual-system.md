# TD §21. Workflow UI visual system

Living documentation of the token, type and spacing system that
`server/templates/workflow-ui/1.0.0/static/src/theme.css` actually implements, written from that
file (not from aspiration). Candidate design-system material from the BAM-fork eval
(`ui_guideines/default/07-states-and-motion.md`, `08-tokens-type-space.md`) proposed a larger,
more elaborate system; a tester (4a8eab) checked it against the real UI and found its content/flow
sections (intake flow, welcome/dictation screens) don't exist here, but its colour semantics and
scale structure do match, once narrowed to what `theme.css` and `App.tsx` actually build. This
page keeps only the verified part. A missing colour, size or motion here is a gap to fill, not a
licence to invent one inline in a component.

## 1 Colour tokens

One `:root` block for light, one value set under `[data-theme="dark"]`. A component never writes
a colour of its own; it takes the token.

| Token | Light | Dark | Meaning | Used for |
| --- | --- | --- | --- | --- |
| bg | #F3F6FB | #0B1526 | The window behind the panes | `.app`, `.main` |
| card | #FFFFFF | #101E32 | Pane and card surfaces | `.pane`, `.step`, `.ocard` |
| soft | #EAF3FA | #17273F | Icon chips | `.step .si`, `.ocard h3 .oi`, `.mode-icon` |
| soft2 | #F5F8FD | #142540 | Inputs, quiet buttons, resting rows | `.composer .in`, `.iconbtn`, `.frow input` |
| surface3 | #EAF0F9 | #1A2E4D | Assistant message bubbles | `.msg.ai .b` |
| ink | #0F1B2D | #E6EDF7 | Body text, headings, values | body, `.kv .v` |
| ink2 | #55667F | #93A6C2 | Secondary text, labels, notes | `.scr-t p`, `.st`, `.kv .k` |
| faint | #7B8BA3 | #6A7F9E | Placeholders only | `.composer .in::placeholder`, `.frow .hint` |
| line | #DCE3EE | #22395C | Card edges, 1px dividers | `.pane`, `.pane-h`, `.step`, `.ocard` |
| line-strong | #C5D0E1 | #2E4A73 | Input borders, resting chips | `.composer .in`, `.frow input` |
| blue | #006C99 | #5B83F2 | You can act: links, outlines, running state, focus ring | `.skill:hover .nm`, `.rcheck .ci`, `.tt-b.on` |
| bluefill | #F2F9FD | #5B83F2 | A primary control's fill. Pale in light, solid in dark | `.abtn`, `.rbtn`, `.skill.active .dot` |
| blueink | #006C99 | #FFFFFF | The text/icon pair on bluefill. Never used alone | `.abtn`, `.msg.me .b` |
| bluesoft | rgba(0,108,153,.12) | rgba(91,131,242,.16) | Hover wash on a quiet control | `.sub-row:hover`, `.chip.run` |
| bluehover | rgba(0,108,153,.05) | rgba(91,131,242,.07) | A lighter wash for menu-row/profile-row hover | `.assistant-show:hover`, `.subs`, `.state.err` |
| green | #18804F | #4CC38A | Done, passed, approved | `.done-tick`, `.chip.st-completed` |
| greenfill | #EAF7F0 | rgba(76,195,138,.14) | A finished skill card's fill | `.skill.done .dot` |
| greenline | #BFE6D2 | rgba(76,195,138,.45) | A finished skill card's edge | `.skill.done .dot` |
| donechip | #18804F | #1D9D74 | The solid mark on a finished skill/sub-skill | `.skill.done .dot`, `.sub-row.done .sd` |
| chip | #F2F9FD | #1A2E4D | Neutral chip fill | `.chip.done`, `.chip.review` |
| shadow | 0 10px 30px rgba(15,27,45,.12) | 0 10px 30px rgba(0,0,0,.35) | Anything floating over a pane | menus, modals |
| focus | 0 0 0 2px bg, 0 0 0 4px blue | the same ring | The one focus ring | `:focus-visible` |

Two scoped, non-token colours exist only inside their own rule and never leak out: the stop/reject
button pair (`#FEF3F2`/`#B42318`/`#FDA29B`, `#D92D20`/`#B42318`) and the run-status words
(`.chip.st-stopped`/`.chip.st-sent-back`, `#B42318`/`#B54708`). A new status word gets a token here
before a component uses it, following the same rule as every other colour.

**bluesoft and bluehover are washes, not fills: they are written as a percentage of `blue`'s own
RGB** (0,108,153 in light; 91,131,242 in dark), not of `bluefill`'s, so the wash tints whatever sits
behind it in both themes instead of reading as a near-invisible off-white in light mode. The dark
values were already computed this way; this doc and the matching fix in `theme.css` bring light
into line (2026-12-15, see Amendment below).

## 2 Type

One family (Inter, with a system-font fallback stack so the UI still renders if the bundled face
fails to load), one weight scale in use: 400 (read), 600 (label, button), 700 (title). Sizes
actually used by the template: 12px (chips, meta, uppercase pane-header labels), 13px (grid/editor
body), 14px (the default: body copy, buttons, inputs, skill names, run-step labels), 16px (pane
titles, the empty-state heading), 20px (the welcome heading, the largest text in the product). A
component asking for a size outside this set is asking for a new one, which belongs here first.

## 3 Space, radius and recurring heights

Spacing in actual use: 2, 4, 5, 6, 8, 9, 10, 12, 14, 16, 18, 22px. Most of the product sits on the
8/4 pattern (`8px` is the default gap between siblings, `4px` the step below it); 5px and 9px are
real but rare exceptions (`.kv` row padding, the sub-row dot's gap), not part of an enforced ladder
the way the candidate doc describes — call that out rather than hide it if this page is revised
into a stricter rule later.

Radii in use: 6px (the focus ring, small controls), 7px (the skill dot's active ring), 8px (icon
buttons, steps, output cards), 10px (`.subs`, the tooltip toolbar wrapper), 12px (panes, step rows,
output cards, modals), 999px (every pill: `.abtn`, `.rbtn`, `.chip`, `.sub-row`), 50% (every circle:
`.skill .dot`, `.step .si` is square not circular — check the component before assuming circular).

Heights that recur: 24/32px icon buttons, 40px primary pill / composer controls, 44px skill row
(the minimum hit target for anything a person clicks in a list), 52px pane header, 56px top bar.

## 4 States and motion, as built

The product carries states the same way the eval doc's state table recommends — never colour
alone — but its specific state list (hover/focus/pressed/selected/disabled/loading/empty/error/
success/blocked, one change only on hover, a single declared focus ring) describes a larger set of
components than exist in this template today. What's actually implemented and worth keeping as a
rule: **one focus ring, declared once** (`--focus`, applied via `:focus-visible` only, never a
second ring on a component), and **success/done is never colour alone** — `.done-tick` always pairs
`green` with a check glyph, and the skill card's own name/status text changes ("Approved" /
"N of M sub-skills done" / "Waiting") alongside the dot's colour.

Real motion in this template is three keyframe animations, not the eval doc's full motion table:

| Motion | Duration and curve | Where |
| --- | --- | --- |
| Active-skill pulse | 1.6s ease-in-out, looping | The dot badge on the active skill (`.pulse`) |
| Welcome mark float | 3s ease-in-out, looping | The assistant's welcome mark (`.ce-float`) |
| Welcome mark blink | 4.6s ease-in-out, looping | The welcome mark's eye-blink (`.ce-blink`) |
| Pane/chip hover, press | Implicit CSS `filter`/`box-shadow` change, no explicit duration | `.abtn:hover`, `.skill` rows |

No pane-glide, drag-ghost, lattice-ripple, chart-bar or approving-pill motion exists in this
template; it may exist elsewhere in the product (BAM_UI admin/FDE portal), but that is out of this
page's scope (`client/`, not `server/templates/workflow-ui/`).

## Amendment 2026-12-15 — green done-state fix

Two token-formula bugs confirmed by reading `theme.css` directly and fixed in the same change that
added this page:

1. **The skill-card and sub-skill-pill "done" state rendered in blue, not green.**
   `.skill.done .dot` and `.sub-row.done .sd` used `--bluefill`/`--blue`, the same tokens as the
   *active* (running-now) state, so a finished skill and a running skill were distinguished only by
   a label a person had to read, not by colour at a glance. Fixed by adding `--greenfill`,
   `--greenline` and `--donechip` (matching §1's table) and pointing both selectors at them.
2. **`--bluesoft`/`--bluehover` in light mode were computed from `--bluefill`'s RGB
   (242,249,253 — itself a near-white) instead of `--blue`'s (0,108,153)**, so every blue hover
   wash in light mode (`.sub-row:hover`, `.assistant-show:hover`, `.state.err`) was nearly
   indistinguishable from the surface behind it. Dark mode's values were already correct (computed
   from dark `--blue`, 91,131,242). Fixed to match the same formula in both themes.

Spot-checked by a tester before this page and the fix were accepted as done (GREEN change, no RED
review required — no DB/API/auth surface).
