# unit job with full diagnostics for the unexplained hang / vitest failure: faulthandler thread dumps on a stuck test, py-spy stacks and network/process state when the
# pytest log stops moving for 240 s, verbose test ids, vitest failing test names. Nothing is retried, skipped or relaxed.
phase tools setup_tools; phase clone clone; cd repo
phase install make install
phase pyspy bash -c 'uv tool install py-spy >/dev/null 2>&1 || pip install --user py-spy >/dev/null 2>&1; command -v py-spy'
phase postgres bash -c 'docker run -d --name pg -e POSTGRES_PASSWORD=ci -p 5432:5432 postgres:16.15-alpine && for i in $(seq 1 30); do docker exec pg pg_isready -U postgres && exit 0; sleep 2; done; exit 1'
phase pango sudo apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-noto-core
export SBAM_VALIDATE_PROXY=1 SCHEMA_CHECK_TEST_DSN=postgresql://postgres:ci@localhost:5432/postgres A30_TEST_PG_DSN=postgresql://postgres:ci@localhost:5432/postgres
PYLOG="$OUT/pytest_unit.log"
( last=0; same=0
  while :; do sleep 30
    sz=$(stat -c %s "$PYLOG" 2>/dev/null || echo 0)
    if [ "$sz" = "$last" ] && pgrep -f "pytest tests/unit" >/dev/null; then same=$((same+30)); else same=0; fi; last=$sz
    if [ "$same" -ge 240 ]; then
      emit "STUCK $(date +%s) no output for ${same}s; last: $(tail -c 400 "$PYLOG" | tr '\n' '|')"
      for pid in $(pgrep -f "pytest tests/unit" | head -3); do emit "PYSPY pid=$pid"; sudo "$HOME/.local/bin/py-spy" dump --pid "$pid" 2>&1 | head -60 | while IFS= read -r l; do emit "PS $l"; done; done
      emit "PROCS $(ps -eo pid,ppid,etimes,stat,pcpu,wchan:20,args --sort=-etimes | grep -v ' ps ' | head -25 | cut -c1-170 | tr '\n' '|')"
      emit "NET $(ss -tanp 2>/dev/null | head -20 | tr -s ' ' | tr '\n' '|')"
      emit "DOCKER $(docker ps --format '{{.Names}} {{.Status}}' | tr '\n' ';')"
      emit "PSI $(cat /proc/pressure/memory /proc/pressure/io /proc/pressure/cpu | tr '\n' '|')"
      same=0
    fi
  done ) &
WATCH=$!
phase pytest_unit bash -c 'cd server && uv run pytest tests/unit tests/contract tests/temporal -v -o faulthandler_timeout=420 -p no:cacheprovider'
kill $WATCH 2>/dev/null
emit "PYTEST_RESULT $(tail -1 $PYLOG)"
emit "PYTEST_SLOWEST $(grep -aE 'PASSED|FAILED' $PYLOG | wc -l) tests logged"
grep -a "Timeout\|faulthandler\|Thread 0x" $PYLOG | head -5 | while IFS= read -r l; do emit "FH $l"; done
phase pnpm_test bash -c 'pnpm --dir client test --reporter=verbose'
grep -aE "FAIL|✗|×|AssertionError|Error:|Timeout|timed out" "$OUT/pnpm_test.log" | head -25 | while IFS= read -r l; do emit "VITEST $l"; done
emit "VITEST_RESULT $(grep -aE 'Test Files|Tests ' $OUT/pnpm_test.log | tr -d '\033' | tr '\n' ';')"
