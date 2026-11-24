#!/bin/sh
# Runtime login role `sbam_app` (#433): DML only, so a compromised API or worker can't run DDL, disable
# triggers or truncate. `sbam` stays the owner and runs the migrations (which grant sbam_app its table
# privileges). Idempotent, run as the superuser: from init.sh on a fresh volume, and by the `db-roles`
# one-shot service on every `up`, which also covers existing volumes (init.sh never reruns there).
# Needs SBAM_APP_DB_PASSWORD; PGHOST/PGPASSWORD (set by db-roles) reach a running server.
set -eu
export PGPASSWORD="${PGPASSWORD:-${POSTGRES_PASSWORD:-}}" # deploy: with-secrets.sh loads POSTGRES_PASSWORD from its file

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname postgres \
  -v pw="$SBAM_APP_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE sbam_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L', :'pw')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sbam_app') \gexec
SELECT format('ALTER ROLE sbam_app PASSWORD %L', :'pw') \gexec
GRANT CONNECT ON DATABASE sbam TO sbam_app;
SQL
