# syntax=docker/dockerfile:1.7
# sbam-promptfoo (TD §20.2): pinned Promptfoo CLI. Runs compose/docker/promptfoo/runner.mjs: rubric
# grading jobs in, verdicts out, the grading model reached only through Bifrost (E13.6c, #638).
# Two stages: install the CLI, prune the provider SDKs this container can never reach (it grades
# only through `openai:chat:` against Bifrost), copy the pruned tree into a clean runtime.

# --- build: install and prune ------------------------------------------------------------------
FROM node:22.23-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392 AS build
ENV NPM_CONFIG_UPDATE_NOTIFIER=false
# Lazily imported by promptfoo, so removable: the Codex CLI (`@openai`, not the `openai` chat client
# the grader uses), Azure, Bedrock (`@aws-sdk`/`@smithy`), fal.ai and the SQL parser. `@anthropic-ai`
# must stay: the bundled providers chunk imports it statically and the CLI will not start without it.
ARG NM=/usr/local/lib/node_modules/promptfoo/node_modules
RUN npm install --global --no-audit --no-fund promptfoo@0.124.0 \
 && rm -rf "$NM/@openai" "$NM/@azure" "$NM/@aws-sdk" "$NM/@smithy" "$NM/@fal-ai" \
      "$NM/node-sql-parser"
# CVE-2026-137199 (#1322): promptfoo 0.124.0 bundles cross-spawn 7.0.6, which has a CRITICAL
# command injection on Windows when spawning batch files, fixed in 7.1.0. Overwrite every bundled
# copy with the patched release so the image gate stays honest (a fix exists, so no .trivyignore).
# cross-spawn's API is unchanged across the patch and promptfoo stays pinned at 0.124.0.
RUN set -eux; \
    npm pack cross-spawn@7.1.0 --pack-destination /tmp >/dev/null; \
    mkdir /tmp/cross-spawn-patched; \
    tar -xzf /tmp/cross-spawn-7.1.0.tgz -C /tmp/cross-spawn-patched --strip-components=1; \
    find "$NM" -type d -name cross-spawn | while read -r d; do \
      rm -rf "$d"/*; cp -a /tmp/cross-spawn-patched/. "$d"/; \
    done; \
    rm -rf /tmp/cross-spawn-7.1.0.tgz /tmp/cross-spawn-patched

# --- runtime -----------------------------------------------------------------------------------
FROM node:22.23-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392
LABEL org.opencontainers.image.source="https://github.com/solutionsDigibull/BAM" \
      org.opencontainers.image.vendor="Digibull" \
      org.opencontainers.image.title="sbam-promptfoo"
ENV PROMPTFOO_DISABLE_TELEMETRY=1 \
    PROMPTFOO_DISABLE_UPDATE=1
# Pull Debian security fixes for the base (e.g. perl-base CVEs fixed after the node image was cut).
# The runner needs only `node`: npm, corepack and yarn go (CVE surface).
# hadolint ignore=DL3005
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
      /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
      /usr/local/bin/yarn /usr/local/bin/yarnpkg /opt/yarn-* \
 && groupadd --gid 10001 sbam \
 && useradd --uid 10001 --gid sbam --create-home --shell /usr/sbin/nologin sbam
COPY --from=build /usr/local/lib/node_modules/promptfoo /usr/local/lib/node_modules/promptfoo
# Recreate the launcher as a symlink: COPYing it would dereference it, and entrypoint.js then fails
# to import its sibling chunks.
RUN ln -s ../lib/node_modules/promptfoo/dist/src/entrypoint.js /usr/local/bin/promptfoo
COPY compose/docker/promptfoo/runner.mjs /opt/sbam/runner.mjs
WORKDIR /work
USER 10001:10001
# The runner touches /tmp/heartbeat on every pass (a tmpfs); a stale one means it is stuck.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 \
  CMD ["node", "-e", "process.exit(Date.now()-require('fs').statSync('/tmp/heartbeat').mtimeMs<30000?0:1)"]
CMD ["node", "/opt/sbam/runner.mjs"]
