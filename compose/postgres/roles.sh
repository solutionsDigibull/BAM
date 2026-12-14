#!/bin/sh
# Runtime login role `sbam_app` (#433): DML only, so a compromised API or worker can't run DDL, disable
# triggers or truncate. `sbam` stays the owner and runs the migrations (which grant sbam_app its table
# privileges). Idempotent, run as the superuser: from init.sh on a fresh volume, and by the `db-roles`
# one-shot service on every `up`, which also covers existing volumes (init.sh never reruns there).
# Needs SBAM_APP_DB_PASSWORD; PGHOST/PGPASSWORD (set by db-roles) reach a running server.
set -eu

# Per-role connection ceilings (Postgres counts each role across every database). One role cannot take the
# slots another one needs, so a runaway worker pool cannot starve Temporal or Keycloak. The sum, the
# server's max_connections and the pool defaults are checked by `make pg-budget`
# (docs/runbooks/postgres-connection-budget.md). Space-separated role=limit; applies to roles that exist.
# temporal is deliberately NOT capped here: a cap of 45 (2 stores x 20 + 1) was exceeded by the real stack under load
# (CI, 2026-12-10: "too many connections for role temporal"), because every Temporal service opens its own pool per
# store. Its true ceiling is unmeasured; cap it only after measuring pg_stat_activity on a running stack.
ROLE_CONNECTION_LIMITS="sbam_app=140 sbam=5 keycloak=25 langfuse=40"

export PGPASSWORD="${PGPASSWORD:-${POSTGRES_PASSWORD:-}}" # deploy: with-secrets.sh loads POSTGRES_PASSWORD from its file

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname postgres \
  -v pw="$SBAM_APP_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE sbam_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L', :'pw')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sbam_app') \gexec
SELECT format('ALTER ROLE sbam_app PASSWORD %L', :'pw') \gexec
GRANT CONNECT ON DATABASE sbam TO sbam_app;
SQL

for entry in $ROLE_CONNECTION_LIMITS; do
  role="${entry%%=*}"
  limit="${entry#*=}"
  case "$limit" in '' | *[!0-9]*) echo "roles.sh: bad connection limit '$entry'" >&2; exit 1 ;; esac
  psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname postgres \
    -v role="$role" -v lim="$limit" <<'SQL'
SELECT format('ALTER ROLE %I CONNECTION LIMIT %s', :'role', :'lim'::int)
 WHERE EXISTS (SELECT FROM pg_roles WHERE rolname = :'role') \gexec
SQL
done
