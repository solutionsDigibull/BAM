#!/usr/bin/env bash
# Fast loop for ONE or a few PostgreSQL-fixture test files (the mandatory gate stays scripts/ci/pg_security_gate.sh):
#   scripts/ci/pg_one.sh tests/api/test_ingest_joined_postgres.py [more files or pytest args]
# Takes the same fixture lock as the gate (one fixture user at a time), starts the owned fixture, runs pytest
# with the gate's environment, tears the fixture down. Output stays on the terminal; nothing is cached.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
dir=/tmp/bam-pg-security
lock="${PG_FIXTURE_LOCK:-/tmp/bam-pg-security.lock}"
exec 9>"$lock"
flock -w "${PG_GATE_LOCK_WAIT:-1800}" 9 || { echo "pg_one: could not take $lock" >&2; exit 75; }
export PG_FIXTURE_LOCK_HELD=1
trap '"$root/scripts/ci/pg_security_fixture.sh" down "$dir" >/dev/null 2>&1 || true' EXIT
"$root/scripts/ci/pg_security_fixture.sh" up "$dir"
# shellcheck disable=SC1091
. "$dir/env"
cd server
export PYTHONPATH="api:contracts:workers:tests:tests/unit"
uv run pytest "$@" -q -p no:cacheprovider -m ""
