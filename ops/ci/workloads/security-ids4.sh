phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase pytest_security_ids4 shard_ids 4 server tests/security
emit "SHARDS $(tr '\n' ';' < $OUT/shard-summary.txt)"
