phase tools setup_tools; phase clone clone; cd repo
phase install make install
phase postgres bash -c 'docker run -d --name pg -e POSTGRES_PASSWORD=ci -p 5432:5432 postgres:16.15-alpine && for i in $(seq 1 30); do docker exec pg pg_isready -U postgres && exit 0; sleep 2; done; exit 1'
phase pango sudo apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-noto-core
export SBAM_VALIDATE_PROXY=1 SCHEMA_CHECK_TEST_DSN=postgresql://postgres:ci@localhost:5432/postgres A30_TEST_PG_DSN=postgresql://postgres:ci@localhost:5432/postgres
phase collect bash -c 'cd server && uv run --no-sync pytest tests/unit tests/contract tests/temporal --collect-only -q | tail -3'
emit "COLLECT $(tail -1 $OUT/collect.log)"
phase pytest_unit_xdist4 bash -c 'cd server && uv run --no-sync --with pytest-xdist pytest tests/unit tests/contract tests/temporal -q -n 4 -p no:cacheprovider'
emit "RESULT $(tail -1 $OUT/pytest_unit_xdist4.log)"
