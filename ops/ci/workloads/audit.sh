phase tools setup_tools; phase clone clone; cd repo
export RUNNER_TEMP=$HOME/tmp; mkdir -p "$RUNNER_TEMP"
phase pyaudit bash -c 'cd server && uv export --frozen --no-dev --no-hashes --all-packages --no-emit-workspace -o "$RUNNER_TEMP/req.txt" && { uvx --from pip-audit==2.10.1 pip-audit -r "$RUNNER_TEMP/req.txt" --no-deps --disable-pip -f json -o "$RUNNER_TEMP/py.json" || test -s "$RUNNER_TEMP/py.json"; }'
phase nodeaudit bash -c 'cd client && { pnpm audit --prod --json > "$RUNNER_TEMP/node.json" || test -s "$RUNNER_TEMP/node.json"; }'
phase judge python3 scripts/dependency_audit.py --python "$RUNNER_TEMP/py.json" --node "$RUNNER_TEMP/node.json"
