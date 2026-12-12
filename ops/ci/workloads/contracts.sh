phase tools setup_tools; phase clone clone; cd repo
phase install make install
phase drift make contracts-check
phase gen_tests bash -c 'cd server && uv run pytest tests/contract/test_contracts_gen.py -v'
phase ts_strict pnpm --dir client typecheck
