# cold vs warm dependency installs in one VM: what a cache hit saves. cold = empty uv/pnpm caches; warm = caches kept, .venv/node_modules removed.
phase tools setup_tools; phase clone clone; cd repo
phase cold_install make install
rm -rf server/.venv client/node_modules
phase warm_install make install
phase cache_sizes bash -c 'du -sm ~/.cache/uv ~/.local/share/pnpm 2>/dev/null || du -sm ~/.cache ~/.local/share 2>/dev/null'
emit "CACHE_MB $(du -sm ~/.cache/uv 2>/dev/null | cut -f1) uv, $(du -sm ~/.local/share/pnpm 2>/dev/null | cut -f1) pnpm"
