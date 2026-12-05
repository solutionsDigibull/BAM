phase tools setup_tools; phase clone clone; cd repo
phase sync bash -c 'cd server && uv sync --locked'
phase replay bash -c 'cd server && uv run pytest tests/temporal/test_replay_histories.py -v'
phase leaks docker run --rm -v "$PWD:/repo" -w /repo zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f dir --redact --no-banner --exit-code 1 server/tests/temporal/histories
