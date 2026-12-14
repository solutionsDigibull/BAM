#!/usr/bin/env bash
# Mandatory PostgreSQL security gate: starts the isolated owned fixture, runs EVERY test that depends
# on it (fixed-login principals, RLS barrier, inbox, admission, terminal finance, central session
# schema, platform routines), and fails on any failure OR any skip. Used by CI and locally.
#   scripts/ci/pg_security_gate.sh            (from the repository root)
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
dir=/tmp/bam-pg-security
# One gate (or fixture user) at a time: the fixture, sockets and cluster roles are shared by name.
lock="${PG_FIXTURE_LOCK:-/tmp/bam-pg-security.lock}"
exec 9>"$lock"
flock -w "${PG_GATE_LOCK_WAIT:-1800}" 9 || { echo "pg-security gate: could not take $lock" >&2; exit 75; }
export PG_FIXTURE_LOCK_HELD=1
# Refuse to start on a nearly full /tmp (a full tmpfs corrupts the junit file and the pytest temp dirs).
free_kb=$(df --output=avail -k /tmp | tail -1)
if [ "$free_kb" -lt "${PG_GATE_MIN_TMP_KB:-2097152}" ]; then
  echo "pg-security gate: /tmp has only $((free_kb / 1024)) MiB free (need >= 2048); clean it first" >&2
  exit 74
fi
# Evidence: full output, junit and /tmp usage are kept OUTSIDE /tmp on failure (last 10 runs retained).
stamp=$(date +%Y%m%d-%H%M%S)
evidence="${PG_GATE_EVIDENCE:-$(cd "$(git rev-parse --git-common-dir)/.." && pwd)/.workspace/evidence/pg-gate}/$stamp"
mkdir -p "$evidence"
xml="$evidence/junit.xml"
exec > >(tee "$evidence/output.log") 2>&1
( while sleep 30; do echo "$(date +%T) $(df -h /tmp | tail -1 | awk '{print $3" used "$5}') $(du -sh /tmp 2>/dev/null | cut -f1)" >> "$evidence/tmp-usage.log"; done ) &
sampler=$!
cleanup() {
  kill "$sampler" 2>/dev/null || true
  "$root/scripts/ci/pg_security_fixture.sh" down "$dir" >/dev/null 2>&1 || true
}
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
uv run pytest $files -q -p no:cacheprovider -m "" --junitxml="$xml" || status=$?
python3 "$root/scripts/ci/assert_no_pg_skips.py" "$xml" || status=$?
# Retention: keep the evidence of a failing run; drop a passing run's bulk, keep the newest 10 dirs.
if [ "$status" -eq 0 ]; then rm -f "$xml"; fi
ls -1dt "$(dirname "$evidence")"/*/ 2>/dev/null | tail -n +11 | xargs -r rm -rf
echo "pg-security gate evidence: $evidence"
exit $status
