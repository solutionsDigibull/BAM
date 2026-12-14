# pytest-xdist evaluated WITHOUT touching the lock files: `uv run --with pytest-xdist` (an ephemeral overlay), same tests, same assertions.
phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase collect bash -c 'cd server && uv run --no-sync pytest tests/security --collect-only -q | tail -3'
emit "COLLECT $(tail -1 $OUT/collect.log)"
phase pytest_security_xdist4 bash -c 'cd server && uv run --no-sync --with pytest-xdist pytest tests/security -q -n 4 -p no:cacheprovider'
emit "RESULT $(tail -1 $OUT/pytest_security_xdist4.log)"
phase pytest_security_xdist4_loadfile bash -c 'cd server && uv run --no-sync --with pytest-xdist pytest tests/security -q -n 4 --dist loadfile -p no:cacheprovider'
emit "RESULT_LOADFILE $(tail -1 $OUT/pytest_security_xdist4_loadfile.log)"
