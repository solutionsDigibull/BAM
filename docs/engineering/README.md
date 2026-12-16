# Engineering metadata

The records that explain and govern how SBAM is built: decisions, handoffs, ledgers, ownership, the changelog,
plans and agent rules. They are scattered on purpose (each lives where its tool or reader expects it), so
[`manifest.json`](manifest.json) is the one inventory. It is **mandatory** (a checker fails on missing,
malformed or stale metadata) and **removable** (one command strips it; the product is unaffected, and that is
machine-verified).

## Rules

1. Every metadata artifact has a row in `manifest.json` (schema: [`manifest.schema.json`](manifest.schema.json)):
   `path` (file, directory or glob), `kind` (decision, handoff, ledger, ownership, changelog, plan,
   agent-rules, state), `required`, `removable`, `owner` (a role, never a person), `update_when`, `validate`.
2. `removable` is `true` only if nothing in `server/`, `client/`, `compose/`, `scripts/` or `.github/` reads the
   artifact. The core rows (`AGENTS.md`, `CHANGELOG.md`, `.github/CODEOWNERS`, `docs/adr`, and this layer's own
   files) are required and never removable.
3. A PR that changes `server/`, `compose/` or `client/src/` also changes `CHANGELOG.md`. A decision that changes
   how SBAM is built gets an ADR. To skip the changelog (typo, test-only, no behaviour change), put
   `[skip-changelog]` in a commit message or the PR description and say why.

## Commands

```bash
make metadata-check              # manifest valid, required artifacts present, validators pass
make metadata-verify-removable   # proves the layer can be stripped without touching the product
python3 scripts/ci/engineering_metadata.py check --base origin/dev   # also the CHANGELOG freshness rule
python3 scripts/ci/engineering_metadata.py strip                     # dry run: list the removable files
python3 scripts/ci/engineering_metadata.py strip --apply             # delete exactly those files
python3 scripts/ci/engineering_metadata.py inspect docs/adr          # one artifact's row + live status
python3 scripts/ci/engineering_metadata.py search decision           # rows matching a term, any field
python3 scripts/ci/engineering_metadata.py update docs/adr --field owner --value platform-lead
python3 scripts/ci/engineering_metadata.py regenerate                # canonical formatting, no value change
```

`make standards` runs `metadata-check`, so it also runs in pre-commit and the CI `lint` job (CI adds
`--base` on pull requests). Exit codes: 0 ok, 1 violation, 2 usage.

`inspect`/`search` are read-only (for a 24-row manifest `jq`/an editor would do the same job; these just
read the schema's own fields instead of raw JSON, and `inspect` also reports whether the artifact exists
and its validator's current result). `update` changes one field of one row in place, refuses a value
`check` would then reject (bad enum, bad owner slug, wrong type, a core artifact's required/removable/kind
weakened), and rolls back if the result would make the manifest itself invalid. `regenerate` only
re-sorts and re-formats the file; it never changes a value, and running it twice in a row is a no-op.

## Add an artifact

Create the file, add a row (pick the narrowest `validate`: `exists`, `nonempty`, `adr-index`,
`changelog-format` or `codeowners`) — by hand, or `update PATH --field F --value V` after adding a
minimal row by hand (there is no `add`: a brand-new row needs a human-written `update_when`, which `update`
deliberately doesn't invent for you) — set `removable` to `true` only if no code reads it, run
`make metadata-check` and `make metadata-verify-removable`. A `removable` row that something starts reading
makes `metadata-verify-removable` fail and name the reader.

## Remove an artifact, or the layer

Delete the file and its row together (a row whose path is gone is a stale-manifest failure). To strip the
whole removable set run `strip --apply`. The machinery itself (this directory, `scripts/ci/engineering_metadata.py`,
the Makefile targets, the CI step and the pre-commit hook) is not stripped by that command because the Makefile,
CI and pre-commit read it; to drop the layer entirely, remove those in one PR after `strip --apply`.

## Components

A different, finer-grained layer from the one above: not a repo-governance artifact (a whole file or
directory, like `AGENTS.md`), but a first-party source component's own record — purpose, planned
architecture if its current shape is not final, the commit and date it was last verified against,
dependencies on other tracked components, short decision notes (with the agent session that made
them, when there was one), and unfinished work. The inventory is
[`components.json`](components.json) (schema: [`components.schema.json`](components.schema.json)).

Not every component needs to be tracked here; this grows as components are touched and verified, not
by a one-time pass over the whole tree. A component with no row is simply not yet tracked, which
`check` treats as fine — it validates what *is* tracked (the file exists, every `path` is schema-valid,
every `dependencies` entry resolves to another tracked component), not universal coverage.

### Commands

```bash
make components-check                                              # schema, paths exist, dependencies resolve
python3 scripts/ci/component_metadata.py search TERM                # components whose fields contain TERM
python3 scripts/ci/component_metadata.py show PATH                   # one component's full record
python3 scripts/ci/component_metadata.py update PATH --purpose TEXT --owner SLUG   # create or edit
python3 scripts/ci/component_metadata.py update PATH --add-decision TEXT --session TEXT
python3 scripts/ci/component_metadata.py update PATH --add-unfinished TEXT
python3 scripts/ci/component_metadata.py regenerate PATH             # stamp last_verified_commit/date to HEAD/today
python3 scripts/ci/component_metadata.py remove PATH                 # a component's code was removed or merged away
```

`make standards` runs `components-check` too (so it runs in pre-commit and the CI `lint` job). There is
no freshness rule here yet: nothing forces a PR that touches a tracked component to update its record.
Run `regenerate` after re-checking one still matches reality.

### Add or update a component

`update PATH --purpose "..." --owner slug` creates the row if `PATH` is new (both flags are required
the first time; after that, each flag is independent — pass only what changed). `--add-decision`/
`--add-unfinished` append; there is no in-place edit of one existing decision or unfinished-work entry
other than `--remove-unfinished` (exact text match) — add a fresh entry instead of rewriting history.
