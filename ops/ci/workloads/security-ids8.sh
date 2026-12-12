phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase pytest_security_ids8 shard_ids 8 server tests/security
emit "SHARDS $(tr '\n' ';' < $OUT/shard-summary.txt)"
