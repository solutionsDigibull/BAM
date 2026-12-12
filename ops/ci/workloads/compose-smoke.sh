# Mirrors ci.yml compose-smoke step by step (minus the iptables egress guard): make up (one retry), runtime registry sync, make test-int, ZAP baseline,
# Keycloak login e2e, stack e2e. Containers' memory is sampled after each stage.
phase tools setup_tools; phase clone clone; cd repo
export ENV_FILE=compose/.env.ci
phase uvsync bash -c 'cd server && uv sync --locked'
phase envfile bash -c 'while IFS= read -r line; do case "$line" in *=change-me-*) echo "${line%%=*}=$(openssl rand -hex 32)" ;; *) echo "$line" ;; esac; done < compose/.env.example > "$ENV_FILE"; chmod -R a+rwX client'
cm() { emit "CONTAINERS $1 n=$(docker ps -q | wc -l) docker_mem_mb=$(docker stats --no-stream --format '{{.MemUsage}}' | awk '{v=$1; if (v ~ /GiB/) {sub(/GiB/,"",v); s+=v*1024} else if (v ~ /MiB/) {sub(/MiB/,"",v); s+=v}} END{printf "%d", s}')"; }
phase make_up bash -c 'make up ENV_FILE="$ENV_FILE" || { make down ENV_FILE="$ENV_FILE"; make up ENV_FILE="$ENV_FILE"; }'; cm after_up
phase registry bash -c 'docker build -q -f compose/docker/skill-runtime.Dockerfile -t skill-runtime:ci . && digest="$(docker image inspect --format "{{.Id}}" skill-runtime:ci)" && docker run --rm --network none skill-runtime:ci sbam-runtime-registry --image-digest "$digest" > runtime_registry.json && pw="$(sed -n "s/^SBAM_DB_PASSWORD=//p" "$ENV_FILE")" && port="$(sed -n "s/^POSTGRES_PORT=//p" "$ENV_FILE")" && (cd server && DATABASE_URL="postgresql://sbam:$pw@127.0.0.1:${port:-5432}/sbam" uv run python -m sbam_api.registry.sync ../runtime_registry.json --activate)'
export SKILL_RUNTIME_IMAGE=skill-runtime:ci
phase test_int make test-int ENV_FILE="$ENV_FILE"; cm after_test_int
phase pnpm_install pnpm --dir client install --frozen-lockfile
phase pw_install pnpm --dir client exec playwright install --with-deps chromium
seed="$(sed -n 's/^SEED_USER_PASSWORD=//p' "$ENV_FILE")"
phase e2e_keycloak env E2E_SEED_PASSWORD="$seed" E2E_BASE_URL=http://localhost:3000 E2E_KEYCLOAK=1 pnpm --dir client exec playwright test --project keycloak; cm after_keycloak
phase e2e_stack env E2E_SEED_PASSWORD="$seed" E2E_BASE_URL=http://localhost:3000 E2E_STACK=1 E2E_RUN_ID=prof-1 pnpm --dir client exec playwright test --project stack; cm after_stack
