phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase pytest_api bash -c 'cd server && uv run pytest tests/api -q -x'
