# Local agent sidecar (agent package mode). Built on a Claude Code CLI image (node, the CLI, python with
# ruff, mypy and black). Locally: BASE=claude-runner:pilot2. The CLI token is never baked in.
ARG BASE=claude-runner:pilot2
FROM ${BASE}
COPY --chown=node:node server.py PROMPT.md INTERFACE.md /opt/agent-runner/
COPY --chown=node:node gates/ /opt/agent-runner/gates/
USER node
WORKDIR /opt/agent-runner
ENTRYPOINT ["python3", "/opt/agent-runner/server.py"]
