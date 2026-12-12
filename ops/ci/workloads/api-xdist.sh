phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase collect bash -c 'cd server && uv run --no-sync pytest tests/api --collect-only -q | tail -3'
emit "COLLECT $(tail -1 $OUT/collect.log)"
phase pytest_api_xdist4 bash -c 'cd server && uv run --no-sync --with pytest-xdist pytest tests/api -q -n 4 -p no:cacheprovider'
emit "RESULT $(tail -1 $OUT/pytest_api_xdist4.log)"
