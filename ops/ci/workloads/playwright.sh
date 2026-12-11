phase tools setup_tools; phase clone clone; cd repo
phase pnpm_install pnpm --dir client install --frozen-lockfile
phase pw_install pnpm --dir client exec playwright install --with-deps chromium
phase e2e pnpm --dir client e2e
