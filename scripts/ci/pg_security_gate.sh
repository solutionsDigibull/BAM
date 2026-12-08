#!/usr/bin/env bash
# Mandatory PostgreSQL security gate: starts the isolated owned fixture, runs EVERY test that depends
# on it (fixed-login principals, RLS barrier, inbox, admission, terminal finance, central session
# schema, platform routines), and fails on any failure OR any skip. Used by CI and locally.
#   scripts/ci/pg_security_gate.sh            (from the repository root)
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
dir=/tmp/bam-pg-security
cleanup() { "$root/scripts/ci/pg_security_fixture.sh" down "$dir" >/dev/null 2>&1 || true; }
trap cleanup EXIT
"$root/scripts/ci/pg_security_fixture.sh" up "$dir"
# shellcheck disable=SC1091
. "$dir/env"
cd server
# Every test file that reads a fixture variable or pins an owned socket (self-extending).
# (1) any test that reads a fixture variable, imports a fixture module or pins an owned socket, and
# (2) every test file named *postgres* or *_pg*: a new suite cannot be left out by accident.
files=$( { grep -rlE "BAM_FIXED_LOGIN_TEST_DSN|BAM_INBOX_TEST_DSN|BAM_TERMINAL_TEST_DSN|CENTRAL_AUTH_TEST_URL|IDENTITY_PERSISTENCE_TEST_URL|bam\.fixed_login_fixture|9adc59-socket|test_project_tenant_root_postgres|test_consumer_inbox_postgres|test_fixed_login_security_postgres" tests --include='*.py'; find tests \( -name '*postgres*.py' -o -name '*_pg.py' -o -name '*_pg_*.py' \) -name 'test_*.py'; } | grep -v __pycache__ | sort -u)
echo "pg-security gate: $(echo "$files" | wc -l) test files"
export PYTHONPATH="api:contracts:workers:tests:tests/unit"
status=0
# -m "" overrides the default "not integration": the PostgreSQL integration tests are part of the gate.
uv run pytest $files -q -p no:cacheprovider -m "" --junitxml=/tmp/pg-security-gate.xml || status=$?
python3 "$root/scripts/ci/assert_no_pg_skips.py" /tmp/pg-security-gate.xml || status=$?
exit $status
