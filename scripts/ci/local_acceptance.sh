#!/usr/bin/env bash
# One-commit local acceptance: `make check` (lint, typecheck, full server + client tests, contract and
# migration checks, production client build), the mandatory PostgreSQL security gate, Playwright, and
# the real Keycloak/Auth.js/API/PostgreSQL/Next browser journeys. Every stage is logged and its exit
# status recorded; the run NEVER stops at the first failure so one report covers everything.
#   scripts/ci/local_acceptance.sh [LOGDIR]       (from the repository root, Node 22 on PATH)
set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"; cd "$root"
log="${1:-/tmp/bam-acceptance}"; mkdir -p "$log"; : >"$log/summary.txt"
export UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT="$root/server/.venv"  # isolated loader children import THIS checkout
# The shared local virtualenv's editable install may point at ANOTHER worktree: import this checkout.
export PYTHONPATH="$root/server/api:$root/server/contracts:$root/server/workers:$root/server/tests:$root/server/tests/unit:$root/server/tests/security"
commit="$(git rev-parse HEAD)"; echo "commit $commit" >>"$log/summary.txt"
stage() { # name, command...
  local name="$1"; shift; local t0=$SECONDS
  echo "== $name" >&2
  ( "$@" ) >"$log/$name.log" 2>&1; local rc=$?
  echo "$name rc=$rc $((SECONDS - t0))s" >>"$log/summary.txt"
}
stage preflight   bash -c 'make preflight'
stage lint        bash -c 'make lint'
stage typecheck   bash -c 'make typecheck'
stage contracts   bash -c 'make contracts-check'
stage migrations  bash -c 'make migrations-check'
stage server-tests bash -c 'cd server && .venv/bin/python -m pytest'
stage client-tests bash -c 'pnpm --dir client test'
stage client-build bash -c 'pnpm --dir client build'
stage pg-gate     bash -c 'scripts/ci/pg_security_gate.sh'
stage playwright  bash -c 'rm -rf client/test-results; cd client && CI=1 pnpm exec playwright test --project=default --workers=3 --reporter=list'
# real stack (routing OFF: see the checkpoint for why ON is not possible yet)
export PG_SOCKET=/tmp/bam-q-9adc59-socket PG_CONTAINER=bam-pg-security-fixture PG_ADMIN_DB=labcontrol SESSION_ENFORCEMENT=on
stage fixture-up  bash -c 'scripts/ci/pg_security_fixture.sh up /tmp/bam-pg-security'
stage real-up     bash -c 'scripts/e2e/real_stack.sh up'
stage real-run    bash -c 'scripts/e2e/real_stack.sh run'
stage real-down   bash -c 'scripts/e2e/real_stack.sh down; scripts/ci/pg_security_fixture.sh down /tmp/bam-pg-security'
echo "done" >>"$log/summary.txt"
