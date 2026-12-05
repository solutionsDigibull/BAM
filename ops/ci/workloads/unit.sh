phase tools setup_tools; phase clone clone; cd repo
phase install make install
phase postgres bash -c 'docker run -d --name pg -e POSTGRES_PASSWORD=ci -p 5432:5432 postgres:16.15-alpine && for i in $(seq 1 30); do docker exec pg pg_isready -U postgres && exit 0; sleep 2; done; exit 1'
phase pango sudo apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-noto-core
export SBAM_VALIDATE_PROXY=1 SCHEMA_CHECK_TEST_DSN=postgresql://postgres:ci@localhost:5432/postgres A30_TEST_PG_DSN=postgresql://postgres:ci@localhost:5432/postgres
# watchdog (diagnostic only): if pytest is still running after 1500 s (normal: ~1100 s) report what it is doing, once per 300 s, without touching it
( for k in 1 2 3 4 5 6; do sleep $((k==1?1500:300)); emit "WATCHDOG $k $(ps -eo pid,etimes,stat,pcpu,args --sort=-etimes | grep -E 'pytest|docker|caddy|uv ' | grep -v grep | head -8 | cut -c1-160 | tr '\n' '|')"; emit "WATCHDOG_LOG $(tail -c 300 $OUT/pytest_unit.log | tr '\n' '|')"; emit "WATCHDOG_NET $(ss -tn state established 2>/dev/null | head -6 | tr '\n' '|')"; done ) &
phase pytest_unit bash -c 'cd server && uv run pytest tests/unit tests/contract tests/temporal -v -p no:cacheprovider'
phase pnpm_test pnpm --dir client test
