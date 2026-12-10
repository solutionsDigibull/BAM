# Dependency prune review, 2026-12-10

Scope: Python (`server/api`, `server/workers`, `server/contracts`, the root `server/pyproject.toml` dev group), the client
(`client/package.json`) and Dockerfile package installs. Method: AST import scan of every `*.py` under `server/` (api, workers,
contracts, tests, scripts, evals; 4 packages x 4 files), mapped through the installed distributions'
top-level names (`importlib.metadata.packages_distributions`); then grep of Dockerfiles, compose, CI workflows and the Makefile for
tools run by name, and a text scan of the client sources, configs, scripts and workflows.

**Result: nothing was proven unused, so no manifest or lockfile changed.** Every declared package is imported, run by name,
loaded dynamically, or required by something that is. No item needs an online lock.

A package counts as used if any of these holds: imported in code; run as `python -m X` or a console script; named in config
strings or plugin lists; loaded dynamically by a framework (FastAPI form parsing, uvicorn extras, pytest plugins, mypy stubs);
or a required peer dependency.

## Python

| Package | Declared in | Evidence | Decision | Verification |
|---|---|---|---|---|
| alembic, boto3, cryptography, fastapi, httpx, jsonschema, openpyxl, pydantic-settings, pyjwt, sqlalchemy, sqlglot, temporalio, psycopg | api | Imported in `server/api/sbam_api` (AST) | Keep | AST scan |
| `psycopg[binary]` | api | Driver loaded by URL scheme (`postgresql+psycopg`); also imported directly in 7 api files | Keep | AST scan |
| `python-multipart` | api | Never imported: FastAPI loads it at request time for `Form()` / `UploadFile` (`filetypes/router.py`, `masters/router.py`) | Keep (dynamic) | grep |
| `uvicorn[standard]` | api | `sbam_api/serve.py` imports uvicorn; `compose/compose.override.yaml` runs `watchfiles` and states it comes from this extra; `sbam_api/filetypes/config.py` imports `yaml`, which api does not declare, so pyyaml arrives through this extra | Keep | grep |
| `opentelemetry-exporter-otlp-proto-http`, `-instrumentation-fastapi`, `-instrumentation-httpx`, `-instrumentation-sqlalchemy`, `-sdk` | api | One import each in `core/telemetry.py`, `core/bulkhead_metrics.py` (exporters, FastAPI/httpx/SQLAlchemy instrumentors, sdk) | Keep | AST scan per submodule |
| `pyjwt[crypto]` with a direct `cryptography` | api | `jwt` imported; `cryptography` imported in 2 api files. The extra duplicates the direct pin but costs nothing and states intent | Keep | AST scan |
| `sbam-contracts`, `sbam-api` | api, workers, root | Workspace members, imported everywhere | Keep | AST scan |
| `email-validator` | contracts | `sbam_contracts/identity.py` imports `validate_email` | Keep | AST scan |
| `pydantic`, `rfc8785` | contracts | Imported in contracts | Keep | AST scan |
| `bandit==1.9.4`, `ruff==0.16.10`, `mypy==2.4.0` | workers | Never imported, run by the build worker at run time: `build/gates/toolchain.py` `LocalExecutor` runs `python -m ruff / mypy / bandit` (`COMMANDS`); `compose/docker/toolchain.Dockerfile` pins the same versions | Keep (runtime tools; the worker image installs with `--no-dev`) | grep, `static_tools.py` |
| `black==26.10.1` | workers | Imported in `build/codegen/bundle.py`, `build/gates/static_tools.py`, `build/workflow_server.py` | Keep | AST scan |
| `cubesandbox`, `defusedxml`, `jinja2`, `langchain-core`, `langchain-openai`, `langgraph`, `olefile`, `packaging`, `pillow`, `pypandoc-binary`, `pypdf`, `pypdfium2`, `python-docx`, `pyyaml`, `weasyprint`, `openpyxl`, `jsonschema` | workers | Each imported in `server/workers/sbam_workers` (1 to 4 files each) | Keep | AST scan |
| `cognee==1.6.5` (extra `knowledge`) | workers | Imported in `knowledge/cognee_backend.py`; installed by `EXTRAS=knowledge` in `server.Dockerfile` | Keep | AST scan |
| `temporalio[opentelemetry]` | api, workers | Imported; extra provides the tracing interceptor | Keep | AST scan |
| `ruff>=0.13`, `black>=25.1`, `mypy>=1.18` | root dev group | Weaker duplicates of the exact pins in workers (a root dependency). Still invoked directly: `Makefile` `uv run ruff check . && uv run black --check .`; a test imports `black`, another `mypy` | Keep: duplicates, but they declare direct use by tests and the Makefile and have no resolution effect | `uv lock --offline --check` clean |
| `openpyxl`, `jsonschema`, `pypdf`, `python-docx` | root dev group | Also declared in a member; tests import all four directly (19, 5, 2 and 4 files) | Keep (direct use should be declared directly) | AST scan |
| `pytest`, `hypothesis`, `moto[s3]`, `httpx2` | root dev group | Imported by tests (694, 10, 2, 5 files). `httpx2.Response` is imported in `tests/security/*` | Keep | AST scan |
| `types-openpyxl`, `types-jsonschema`, `types-pyyaml`, `types-defusedxml`, `types-olefile` | root dev group | Stub packages used by `mypy` (`strict`, files = api, workers, contracts, tests); each stubbed library is imported in the checked code | Keep | AST scan of the stubbed libraries |

Observation, no change: `sbam_api/filetypes/config.py` imports `yaml` but `server/api/pyproject.toml` does not declare pyyaml; it is
supplied transitively by `uvicorn[standard]`. Declaring `pyyaml` in api would be a manifest and lock change that someone with an online lock should make.

## Client (`client/package.json`)

Method: every dependency searched for as an import, `vi.mock`, dynamic import, config string (`next.config.ts`
`optimizePackageImports`, vitest/eslint/playwright configs), script and workflow.

| Package(s) | Evidence | Decision |
|---|---|---|
| All 43 runtime dependencies except the two below | Imported in `src/` (or `e2e/`, `scripts/`) | Keep |
| `monaco-editor` | No direct import, but a required peer of `@monaco-editor/react` (`monaco-editor: '>= 0.25.0 < 1'` in `pnpm-lock.yaml`), which `src/workbench/steps/Step3.tsx` imports | Keep (peer) |
| `server-only` | `import "server-only"` in `src/lib/session.ts`, `src/app/(auth)/failure.ts`; mocked in tests | Keep |
| `@types/node`, `@types/react`, `@types/react-dom`, `@types/d3-force` | Type packages consumed by `tsc --noEmit` (`typecheck` script) | Keep |
| `prettier` | `format` and `format:check` scripts, `make lint` runs `pnpm --dir client format:check`, `.prettierrc` | Keep |
| `eslint`, `eslint-config-next` | `lint` script, `eslint.config.mjs` | Keep |
| `json-schema-to-typescript` | `scripts/gen-contracts.mjs` | Keep |
| `vitest`, `jsdom`, `@vitejs/plugin-react`, `@testing-library/react` | `vitest.config.ts`, `vitest.setup.ts`, 100+ tests | Keep |
| `@playwright/test` | `playwright.config.ts`, `client/e2e`, CI `playwright test` | Keep |
| `typescript` | `tsc`, `eslint.config.mjs` | Keep |

`pnpm install --offline --lockfile-only` was not needed because nothing was removed. Client build/typecheck/vitest were not run (no client change).

## Dockerfiles

| Install | Evidence | Decision |
|---|---|---|
| `server.Dockerfile` apt: `libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 libbrotli1 fonts-noto-*` (worker role only) | WeasyPrint (`sbam_workers`, SOW PDF export) needs Pango/HarfBuzz; the fonts are embedded in PDFs; libbrotli1 is named for a CVE fix (comment in file) | Keep |
| `skill-runtime.Dockerfile`: `curl gnupg ca-certificates` | Used only to add the PGDG apt key, then purged in the same layer (`apt-get purge -y curl gnupg`) | Keep |
| `toolchain.Dockerfile` pip: ruff, black, mypy, bandit | Run by `compose/docker/toolchain/runner.py` (`COMMANDS`); versions match `server/uv.lock` | Keep |
| `agent-runner/Dockerfile` pip: ruff, mypy, black; npm `@anthropic-ai/claude-code` | The runner allowlists exactly these commands (`compose/agent-runner/server.py`); the CLI is the agent process | Keep |
| `promptfoo.Dockerfile` npm `promptfoo`, `ui-builder.Dockerfile` npm install | The image's purpose; ui-builder installs the template's pinned list (`compose/docker/ui-builder/package.json`) | Keep |
| `web.Dockerfile` | `pnpm install --frozen-lockfile` only; prod stage removes npm/corepack | Keep |

Not evaluated: `compose/docker/skill-runtime/requirements.lock` (hash-pinned runtime for generated skills; it is not a project manifest).

## Related change in this branch

`compose/docker/ui-builder.Dockerfile` now pins `node:22.23-slim@sha256:c3de...` (the digest already used by
`promptfoo.Dockerfile` and `agent-runner/Dockerfile`) and its allowlist entry is removed. The image was not rebuilt here.
