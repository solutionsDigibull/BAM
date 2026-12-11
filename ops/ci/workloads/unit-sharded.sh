phase tools setup_tools; phase clone clone; cd repo
phase install make install
phase postgres bash -c 'docker run -d --name pg -e POSTGRES_PASSWORD=ci -p 5432:5432 postgres:16.15-alpine && for i in $(seq 1 30); do docker exec pg pg_isready -U postgres && exit 0; sleep 2; done; exit 1'
export SBAM_VALIDATE_PROXY=1 SCHEMA_CHECK_TEST_DSN=postgresql://postgres:ci@localhost:5432/postgres A30_TEST_PG_DSN=postgresql://postgres:ci@localhost:5432/postgres
cd server
phase pytest_unit_sharded4 shard_pytest 4 . "" $(find tests/unit tests/contract tests/temporal -name 'test_*.py')
emit "SHARDS $(tr '\n' ';' < $OUT/shard-summary.txt)"
