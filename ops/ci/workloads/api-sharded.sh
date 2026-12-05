phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
cd server
phase pytest_api_sharded4 shard_pytest 4 . "" $(find tests/api -name 'test_*.py')
emit "SHARDS $(tr '\n' ';' < $OUT/shard-summary.txt)"
