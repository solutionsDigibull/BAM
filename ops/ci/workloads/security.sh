phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase collect bash -c 'cd server && uv run --no-sync pytest tests/security --collect-only -q | tail -3'
emit "COLLECT $(tail -1 $OUT/collect.log)"
phase pytest_security bash -c 'cd server && uv run --no-sync pytest tests/security -q -p no:cacheprovider'
emit "RESULT $(tail -1 $OUT/pytest_security.log)"
