phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
cd server
phase collect bash -c 'uv run --no-sync pytest tests/security --collect-only -q | tail -3'
emit "COLLECT $(tail -1 $OUT/collect.log)"
phase pytest_security_sharded4 shard_pytest 4 . "" $(ls tests/security/test_*.py)
emit "SHARDS $(tr '\n' ';' < $OUT/shard-summary.txt)"
