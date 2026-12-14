#!/usr/bin/env bash
# Cheap preflight — run BEFORE the expensive PG gate (builder pre-commit, tester pre-gate).
# Failure-focused stdout; complete logs on disk at .workspace/preflight/<ts>.log. Exit != 0 on any FAIL.
# Catches the class of issue that slipped past the PG gate (e.g. SQLite `~`-CHECK create_all breakage).
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 2
LOG_DIR=".workspace/preflight"; mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date +%Y%m%d-%H%M%S).log"; : > "$LOG"
fail=0
run() { local name="$1"; shift; printf '>>> %s\n' "$name" >>"$LOG"
  if ( "$@" ) >>"$LOG" 2>&1; then echo "OK   $name"; else echo "FAIL $name  (see $LOG)"; fail=1; fi; }
echo "preflight (log: $LOG)"
# ruff: only real-error rules (F=pyflakes undefined/unused, E9=syntax); E501 line-length is formatter-handled, not a gate.
run "ruff (F,E9 real errors)"   bash -c "cd server && uv run ruff check --select F,E9 --per-file-ignores 'tests/**:F811' --per-file-ignores 'tests/**:F401' ."
run "single alembic head"       bash -c "cd server && uv run python -c 'from sbam_api.db.migrate import config; from alembic.script import ScriptDirectory; hs=ScriptDirectory.from_config(config()).get_heads(); assert len(hs)==1, hs; print(hs)'"
run "pytest collect (imports)"  bash -c "cd server && uv run pytest tests -q --co -p no:cacheprovider"
# SQLite create_all compat (catches the PG-only `~`-CHECK regression class): a self-contained SQLite-fixture suite.
run "SQLite create_all compat"  bash -c "cd server && uv run pytest tests/api/test_auth.py -q -x -p no:cacheprovider"
# writers inventory is informational (--check exits 1 while backlog>0); report the count, never fail on it
cnt=$(cd server && uv run python ../scripts/writer_inventory.py --check 2>>"../$LOG" | tail -1 || true)
echo "INFO writers: ${cnt:-unavailable}"
if [ "$fail" = 0 ]; then echo "PREFLIGHT OK"; else echo "PREFLIGHT FAILED"; fi
exit "$fail"
