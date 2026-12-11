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
