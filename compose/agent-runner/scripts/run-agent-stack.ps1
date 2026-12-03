# Agent package mode: start a SEPARATE local BAM stack (project name `sbamagent`) from the integration worktree.
# Your current stack (project `sbam`) is only STOPPED, never removed: its volumes and data stay as they are, and
# restore-old-stack.ps1 starts it again.
# RUN THIS YOURSELF in your own PowerShell window. Before: $env:CLAUDE_CODE_OAUTH_TOKEN = "<token>" (never paste it into chat).
# What it does: copies your local-only compose files into the worktree (it does not read them), stops the old stack, builds
# the worker/api/web images from the worktree, and starts everything with the staging runtime and the agent sidecar on.
# Expect 10 to 25 minutes (image builds, then the Keycloak seed job). Nothing is pushed.
$ErrorActionPreference = "Stop"
if (-not $env:CLAUDE_CODE_OAUTH_TOKEN) { throw "Set `$env:CLAUDE_CODE_OAUTH_TOKEN first." }
if ($env:ANTHROPIC_API_KEY) { throw "Unset ANTHROPIC_API_KEY: an API key would override the Teams seat." }
$main = "C:\BAM"
$wt = "C:\BAM\.claude\worktrees\agent-integration"

# 1. your local-only files (not tracked by git, not read by anyone here)
foreach ($f in ".env", "compose.sbam-local.yaml") {
  if (-not (Test-Path "$main\compose\$f")) { throw "$main\compose\$f is missing" }
  Copy-Item "$main\compose\$f" "$wt\compose\$f" -Force
}

# 2. stop (not remove) the old stack
$old = docker ps -q --filter "label=com.docker.compose.project=sbam"
if ($old) { "stopping $(@($old).Count) container(s) of the old stack (project sbam)..."; docker stop $old | Out-Null }

# 3. settings for this run (all in this window only; nothing is written to a file)
$env:AGENT_RUNNER_SECRET = -join ((48..57) + (97..102) | Get-Random -Count 32 | ForEach-Object { [char]$_ })
$env:IMAGE_BUILDER = "docker"               # the Staging image is built on this machine's Docker daemon, through the socket proxy
$env:STAGING_PROXY_ALLOW_BUILD = "1"
$env:LLM_PROJECT_BUDGET_USD = "5"           # BAM's own model spend (SOW, breakdown, UI text) stays under $5
$env:LLM_TENANT_BUDGET_USD = "5"
$env:LLM_BUILD_BUDGET_USD = "5"

# 4. the new stack
Set-Location $wt
docker compose -p sbamagent --env-file compose/.env `
  -f compose/compose.yaml -f compose/compose.override.yaml -f compose/compose.sandbox-local.yaml `
  -f compose/compose.sbam-local.yaml -f compose/compose.staging-runtime.yaml -f compose/compose.agent-runner.yaml `
  up -d --build
"compose exit code: $LASTEXITCODE"
docker compose -p sbamagent ps --format "table {{.Service}}\t{{.Status}}" | Select-Object -First 40
"The Keycloak seed job takes 3 to 8 minutes. When 'docker compose -p sbamagent ps' shows the services healthy, open http://localhost:3000"
"Done. Tell the assistant it finished."
