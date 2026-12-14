phase tools setup_tools; phase clone clone; cd repo
phase install make install
phase postgres bash -c 'docker run -d --name pg -e POSTGRES_PASSWORD=ci -p 5432:5432 postgres:16.15-alpine && for i in $(seq 1 30); do docker exec pg pg_isready -U postgres && exit 0; sleep 2; done; exit 1'
export SBAM_VALIDATE_PROXY=1 SCHEMA_CHECK_TEST_DSN=postgresql://postgres:ci@localhost:5432/postgres A30_TEST_PG_DSN=postgresql://postgres:ci@localhost:5432/postgres
phase pytest_unit_ids4 shard_ids 4 server tests/unit tests/contract tests/temporal
emit "SHARDS $(tr '\n' ';' < $OUT/shard-summary.txt)"
phase pnpm_test pnpm --dir client test
