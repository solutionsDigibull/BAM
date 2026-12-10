# Contributing

The full workflow (issue selection, fork and branch flow, commit style, PR rules, Definition of Done) is in
[`docs/DEVELOPER_GUIDE.md`](docs/DEVELOPER_GUIDE.md). Agent rules are in [`AGENTS.md`](AGENTS.md). This page is
the short version.

## Setup

```bash
make doctor      # check git, uv, node, pnpm, docker
make install     # uv sync --locked + pnpm install --frozen-lockfile
uvx pre-commit install
```

Python 3.12 (`server/.python-version`), Node 22 (`client/.nvmrc`), pnpm pinned by `client/package.json`.

## Before you push

```bash
make check       # lint, typecheck, test, contracts-check, migrations-check, standards, client build
```

Narrower targets: `make lint`, `make typecheck`, `make test`, `make contracts` (regenerate, then commit the
result), `make contracts-check`, `make migrations-check` (exactly one Alembic head), `make compose-lint`
(needs Docker), `make standards` (repository standards, see below).

One backend test: `cd server && uv run pytest tests/unit/test_x.py -k name`.

## Repository standards

`make standards` runs `scripts/ci/check_standards.py`. It fails on: missing required files, a CODEOWNERS file
that does not cover the security perimeter, tracked junk (`__pycache__`, `*.pyc`, `*.log`, `*.out`, `.env*`),
tracked files over 1 MB that are not in `scripts/ci/large-file-allowlist.txt`, Python/Node/pnpm version
drift, `make` targets named in the README or developer guide that do not exist, ADR index problems, new
files directly under `scripts/` (use a subfolder or extend `scripts/ci/scripts-root-allowlist.txt` with a
reason) and tracked files under `.workspace/`.

## Engineering metadata

`make metadata-check` (also run by `make standards`, pre-commit and CI) validates the inventory in
[`docs/engineering/manifest.json`](docs/engineering/manifest.json): required records (ADRs, changelog,
CODEOWNERS, agent rules, handoffs) must exist and be well formed, and a PR that changes `server/`, `compose/`
or `client/src/` must change `CHANGELOG.md` or carry the skip marker. `make metadata-verify-removable` proves
the removable records can be stripped without touching the product. Rules and how to add or remove an
artifact: [`docs/engineering/README.md`](docs/engineering/README.md).

## Rules in brief

- One issue per PR, branch `<issue>-<slug>`, Conventional Commits, PR against `dev`; use the PR template.
- Never hand-edit generated files (`client/src/contracts/`, `server/contracts/schemas/`); run `make contracts`.
- Database changes need one reversible Alembic migration; tenant/RBAC/IDOR tests for new endpoints.
- Security-perimeter paths need code-owner review ([`SECURITY.md`](SECURITY.md), [`.github/CODEOWNERS`](.github/CODEOWNERS)).
- Report vulnerabilities privately, never in public issues: [`SECURITY.md`](SECURITY.md).

## Known gaps

Pre-commit runs `standards`, `contracts-check` (needs `make install` for the client toolchain) and
`migrations-check`, each only when its files change. `make compose-lint` is not a pre-commit hook: its
checks need Docker, so run it yourself when you touch `compose/`; CI runs it. Pre-commit
runs the whole-tree ruff, black and mypy hooks on every relevant commit and cannot replace `make check`.
