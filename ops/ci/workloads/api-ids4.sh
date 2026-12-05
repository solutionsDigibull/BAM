phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase pytest_api_ids4 shard_ids 4 server tests/api
emit "SHARDS $(tr '\n' ';' < $OUT/shard-summary.txt)"
