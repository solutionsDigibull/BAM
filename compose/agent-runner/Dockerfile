# sbam-agent-runner (local development only, never part of CI or a deployment): the Claude Code CLI sidecar of agent
# package mode. Node runs the CLI; Python runs server.py and the gates the agent calls (ruff, mypy, black, the same
# pins as the platform's gate configs). Self-contained: every version is pinned and nothing is built by hand first.
# The CLI token is never baked in; it is passed in the environment when the container starts.
FROM node:22.23-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir ruff==0.16.10 mypy==2.4.0 black==26.10.1 \
 && npm install --global --no-audit --no-fund @anthropic-ai/claude-code@2.1.332
ENV PATH=/opt/venv/bin:${PATH}
COPY --chown=node:node server.py selftest.py PROMPT.md INTERFACE.md /opt/agent-runner/
COPY --chown=node:node gates/ /opt/agent-runner/gates/
USER node
WORKDIR /opt/agent-runner
ENTRYPOINT ["python3", "/opt/agent-runner/server.py"]
