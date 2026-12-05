# The dependency lifecycle of a typical job: toolchain, clone, make install. Run on the current golden (cold) and on a deps candidate (warm).
phase tools setup_tools; phase clone clone; cd repo
phase install make install
emit "TOOLS_PRESENT $(command -v uv node pnpm | tr '\n' ' ')"
