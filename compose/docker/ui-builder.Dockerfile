# sbam-ui-builder: compiles a Workflow UI bundle (React + Vite + TypeScript, template workflow-ui 1.0.0) with
# NO network at run time. The template's pinned packages (compose/docker/ui-builder/package.json, the same list as
# server/templates/workflow-ui/1.0.0/template.yaml) are installed here, at image build time and without install
# hooks; a job only supplies source files. Runs compose/docker/ui-builder/runner.mjs (the sbam-toolchain job protocol).
# Rebuild the image when the template version changes.
FROM node:22.23-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392
LABEL org.opencontainers.image.source="https://github.com/solutionsDigibull/BAM" \
      org.opencontainers.image.vendor="Digibull" \
      org.opencontainers.image.title="sbam-ui-builder"
COPY compose/docker/ui-builder/package.json /opt/ui/package.json
WORKDIR /opt/ui
RUN npm install --ignore-scripts --no-audit --no-fund \
 && groupadd --gid 10001 sbam \
 && useradd --uid 10001 --gid sbam --no-create-home --shell /usr/sbin/nologin sbam \
 && mkdir -p /work && chown 10001:10001 /work
COPY compose/docker/ui-builder/runner.mjs /opt/ui/runner.mjs
WORKDIR /work
USER 10001:10001
# The runner touches /tmp/heartbeat on every pass (a tmpfs); a stale one means it is stuck.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 \
  CMD ["node", "-e", "const s=require('fs').statSync('/tmp/heartbeat');process.exit(Date.now()-s.mtimeMs<30000?0:1)"]
CMD ["node", "/opt/ui/runner.mjs"]
