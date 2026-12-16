# SBAM developer commands. On Windows run these from Git Bash or WSL2.
.PHONY: pg-budget standards workspace-audit workspace-reap doctor map install lint typecheck test check contracts contracts-check migrations-check provision-workspace-key up ps down logs seed test-int e2e reset runtime-registry runtime-registry-load compose-lint

# Compose stack (TD §20.3). ENV_FILE can point at another env file, e.g. `make up ENV_FILE=/tmp/ci.env`.
ENV_FILE ?= compose/.env
# Optional profiles on top of core, one file each: `make up PROFILES=obs,sandbox-local,staging-runtime` (E1.11).
VALID_PROFILES := obs analytics sandbox-local staging-runtime routing
comma := ,
PROFILE_LIST := $(subst $(comma), ,$(PROFILES))
ifneq ($(filter-out $(VALID_PROFILES),$(PROFILE_LIST)),)
$(error unknown PROFILES '$(filter-out $(VALID_PROFILES),$(PROFILE_LIST))'; valid profiles: $(VALID_PROFILES))
endif
# Recipes run in other directories (server/), so use an absolute path, and always quote it (it may hold spaces).
ENV_PATH := $(if $(filter /%,$(ENV_FILE)),$(ENV_FILE),$(CURDIR)/$(ENV_FILE))
COMPOSE := docker compose --env-file "$(ENV_PATH)" -f compose/compose.yaml -f compose/compose.override.yaml 	$(foreach p,$(PROFILE_LIST),-f compose/compose.$(p).yaml)
PROJECT := $(or $(COMPOSE_PROJECT_NAME),sbam)

doctor:
	bash scripts/dev/doctor.sh

map:
	python3 scripts/dev/map.py $(ARGS)

install:
	cd server && uv sync --locked
	pnpm --dir client install --frozen-lockfile

lint:
	cd server && uv run ruff check . && uv run black --check .
	cd server && uv run python ../scripts/ci/check_runtime_lock.py  # skill-runtime lock pinned + hashed (#67)
	pnpm --dir client lint
	pnpm --dir client format:check

# Repository standards (required files, CODEOWNERS perimeter, junk, size cap, version pins, ADRs); stdlib only, offline.
standards:
	python3 scripts/ci/check_standards.py
	@$(MAKE) --no-print-directory metadata-check
	@$(MAKE) --no-print-directory components-check

# Engineering metadata (docs/engineering/README.md): manifest, required artifacts, validators; METADATA_BASE=origin/dev adds the CHANGELOG freshness rule.
.PHONY: metadata-check metadata-verify-removable
metadata-check:
	python3 scripts/ci/engineering_metadata.py check $(if $(METADATA_BASE),--base $(METADATA_BASE))

metadata-verify-removable: # proves the removable metadata can be stripped without touching the product
	python3 scripts/ci/engineering_metadata.py verify-removable

# First-party component metadata (docs/engineering/README.md "Components"): purpose, dependencies,
# decisions, unfinished work, checked against the real repo tree.
.PHONY: components-check
components-check:
	python3 scripts/ci/component_metadata.py check

compose-lint: # deployed envs (dev/staging/prod): digests, ports, secrets, startup order (E16.3, #142); needs docker
	python3 scripts/compose_lint.py

pg-budget: # worst-case Postgres connections vs max_connections (docs/runbooks/postgres-connection-budget.md); stdlib only
	python3 scripts/ci/pg_connection_budget.py

typecheck:
	cd server && uv run mypy
	pnpm --dir client typecheck

test:
	cd server && uv run pytest
	pnpm --dir client test

check: standards pg-budget preflight lint typecheck test contracts-check migrations-check
	pnpm --dir client build

# Pydantic -> JSON Schemas (server/contracts/schemas) + TypeScript (client/src/contracts). Commit the result.
contracts:
	cd server && uv run python -m sbam_contracts.gen

# Fails, naming each file, if the committed generated files differ from a fresh generation.
contracts-check:
	cd server && uv run python -m sbam_contracts.gen --check

# Exactly one Alembic head: two parallel migrations must be regenerated, never merged (#36).
# Cheap pre-gate (real-error lint, single alembic head, collect imports, SQLite create_all compat, writers count): run before the PG gate.
.PHONY: preflight
preflight:
	bash scripts/ci/preflight.sh

migrations-check:
	cd server && test "$$(uv run python -m sbam_api.db.migrate heads | grep -c '(head)')" -eq 1

# Re-record the Temporal replay histories from their fixture runs (E10.6). Review the diff, and keep the
# old file as <name>_before_<change>.json while runs started on the old code can still be running.
.PHONY: record-histories
record-histories:
	cd server && RECORD_HISTORY=1 uv run pytest tests/temporal -k test_record_ -q

# The image `make runtime-registry` builds. With PROFILES=sandbox-local, `up` hands its digest to sandbox-runner
# (a shell variable beats .env in compose substitution) and then loads the registry through the API container.
SKILL_RUNTIME_IMAGE ?= skill-runtime:local
SANDBOX_LOCAL := $(filter sandbox-local,$(PROFILE_LIST))

# AUTH-01: the signing key for server-issued workspace/tenant-selection contexts
# (WORKSPACE_CONTEXT_KEY). A stock `make up` must provision this itself, with no manual step, so it
# is generated once (cryptographically random, `openssl rand -hex 32`) and persisted in the
# gitignored `.workspace/state/` (mode 0700; docs/WORKSPACE-GOVERNANCE.md), never in compose/.env or
# compose/.env.example. Every later `make up` (and every container restart/redeployment that reuses
# this checkout) reads the SAME file, so already-issued workspace contexts keep verifying and every
# service/replica shares one signing authority. Set WORKSPACE_CONTEXT_KEY yourself (env or
# compose/.env) to override this (CI, a shared non-local key, rotation): a shell variable, then
# compose/.env, beats the generated file, same precedence SANDBOX_RUNTIME_DIGEST uses above.
WORKSPACE_KEY_FILE := .workspace/state/workspace_context_key

.PHONY: provision-workspace-key
provision-workspace-key:
	@mkdir -p .workspace/state && chmod 700 .workspace/state
	@[ -n "$$WORKSPACE_CONTEXT_KEY" ] || [ -s "$(WORKSPACE_KEY_FILE)" ] || { umask 177; openssl rand -hex 32 >"$(WORKSPACE_KEY_FILE)"; }
	@[ ! -f "$(WORKSPACE_KEY_FILE)" ] || chmod 600 "$(WORKSPACE_KEY_FILE)"

up: provision-workspace-key
	@test -f "$(ENV_PATH)" || { echo "$(ENV_FILE) not found: cp compose/.env.example compose/.env and set the passwords" >&2; exit 1; }
ifneq ($(SANDBOX_LOCAL),)
	@d="$(SANDBOX_RUNTIME_DIGEST)"; test -n "$$d" || d="$$(docker image inspect --format '{{.Id}}' $(SKILL_RUNTIME_IMAGE) 2>/dev/null)"; \
	if [ -n "$$d" ]; then export SANDBOX_RUNTIME_DIGEST="$$d"; else echo "sandbox-local: $(SKILL_RUNTIME_IMAGE) not built yet; run 'make runtime-registry' (builds it), then 'make up PROFILES=sandbox-local' again" >&2; fi; \
	: "$${WORKSPACE_CONTEXT_KEY:=$$(cat $(WORKSPACE_KEY_FILE))}"; export WORKSPACE_CONTEXT_KEY; \
	$(COMPOSE) up -d --build --wait --wait-timeout 900
	@docker image inspect $(SKILL_RUNTIME_IMAGE) >/dev/null 2>&1 && { $(MAKE) --no-print-directory runtime-registry-load PROFILES=$(PROFILES) || echo "sandbox-local: registry not loaded; fix the error above and run 'make runtime-registry-load PROFILES=$(PROFILES)'" >&2; } || true
else
	@: "$${WORKSPACE_CONTEXT_KEY:=$$(cat $(WORKSPACE_KEY_FILE))}"; export WORKSPACE_CONTEXT_KEY; \
	$(COMPOSE) up -d --build --wait --wait-timeout 900
endif

ps:
	$(COMPOSE) ps

# --remove-orphans also stops profile services started with PROFILES=..., even when PROFILES isn't given here.
down:
	$(COMPOSE) down --remove-orphans

logs:
	$(COMPOSE) logs -f --tail=200 $(s)

seed:
	@echo "seed: nothing to seed yet. The dev realm's users come from the Keycloak import; data seeding lands with #54/#55."

# Integration tests against the running stack (TD §19.3); brings the stack up first if needed.
test-int: up
	cd server && uv run pytest -m integration

e2e:
	pnpm --dir client e2e

# skill-runtime image + its runtime registry, synced into the running stack (#67). Needs `make up`.
runtime-registry:
	docker build -q -f compose/docker/skill-runtime.Dockerfile -t skill-runtime:local .
	docker run --rm --network none skill-runtime:local sbam-runtime-registry \
	  --image-digest "$$(docker image inspect --format '{{.Id}}' skill-runtime:local)" > runtime_registry.json
	cd server && DATABASE_URL="postgresql://sbam:$$(sed -n 's/^SBAM_DB_PASSWORD=//p' "$(ENV_PATH)")@127.0.0.1:$${POSTGRES_PORT:-5432}/sbam" \
	  uv run python -m sbam_api.registry.sync ../runtime_registry.json --activate

# Loads the registry of $(SKILL_RUNTIME_IMAGE) through the running API container, so it needs no host uv or DB access.
# Safe to repeat: the sync upserts by image digest. Needs `make up` and a built image (`make runtime-registry` builds it).
runtime-registry-load:
	@d="$$(docker image inspect --format '{{.Id}}' $(SKILL_RUNTIME_IMAGE) 2>/dev/null)"; \
	test -n "$$d" || { echo "$(SKILL_RUNTIME_IMAGE) not found: run 'make runtime-registry' first" >&2; exit 1; }; \
	$(COMPOSE) ps --status running --services 2>/dev/null | grep -qx sbam-api || { echo "sbam-api is not running: run 'make up' first" >&2; exit 1; }; \
	docker run --rm --network none $(SKILL_RUNTIME_IMAGE) sbam-runtime-registry --image-digest "$$d" \
	  | $(COMPOSE) exec -T sbam-api python -m sbam_api.registry.sync /dev/stdin --activate

# The only destructive target: stops the stack and deletes every volume (database, storage, signatures,
# and the profile volumes such as Langfuse's).
reset:
	@test "$(CONFIRM)" = yes || { echo "reset deletes all stack data. Run: make reset CONFIRM=yes" >&2; exit 1; }
	$(COMPOSE) down -v --remove-orphans
	docker volume ls -q --filter label=com.docker.compose.project=$(PROJECT) | xargs -r docker volume rm

# Workspace lifecycle (docs/WORKSPACE-GOVERNANCE.md): audit for stray BAM directories/worktrees, reap expired scratch.
workspace-audit:
	@scripts/ops/workspace.sh audit
workspace-reap: # dry run; add APPLY=1 to remove (state is preserved first)
	@scripts/ops/workspace.sh reap $(if $(APPLY),--apply,)
