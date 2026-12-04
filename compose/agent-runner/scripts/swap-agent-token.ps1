# Swap ONLY the agent sidecar's Claude token (and rebuild it with the updated agent rules), without restarting the workers.
# Needed after a new /login or a revoked token: the sidecar holds its own token, separate from your Claude Code login.
# RUN THIS YOURSELF in your own PowerShell window. Before:
#   1. be logged in to Claude Code with the account that should pay for the agent (claude, then /login),
#   2. run:  claude setup-token     (it prints a token starting sk-ant-oat...; type or paste it only into PowerShell),
#   3. set it:  $env:CLAUDE_CODE_OAUTH_TOKEN = "<the new token>"     (never paste it into chat).
$ErrorActionPreference = "Stop"
if (-not $env:CLAUDE_CODE_OAUTH_TOKEN) { throw "Set `$env:CLAUDE_CODE_OAUTH_TOKEN first (see the header of this script)." }
if ($env:ANTHROPIC_API_KEY) { throw "Unset ANTHROPIC_API_KEY: an API key would override the Teams seat." }
$wt = "C:\BAM\.claude\worktrees\agent-integration"
# the workers already hold the shared secret: reuse it so they keep talking to the sidecar
$secret = (docker exec sbamagent-worker-llm-1 printenv AGENT_RUNNER_SECRET).Trim()
if (-not $secret) { throw "worker-llm has no AGENT_RUNNER_SECRET: is the sbamagent stack running?" }
$env:AGENT_RUNNER_SECRET = $secret
Set-Location $wt
docker compose -p sbamagent --env-file compose/.env `
  -f compose/compose.yaml -f compose/compose.override.yaml -f compose/compose.sandbox-local.yaml `
  -f compose/compose.sbam-local.yaml -f compose/compose.staging-runtime.yaml -f compose/compose.agent-runner.yaml `
  up -d --build --no-deps --force-recreate agent-runner
"compose exit code: $LASTEXITCODE"
for ($i = 0; $i -lt 30; $i++) {
  $h = docker inspect --format '{{.State.Health.Status}}' sbamagent-agent-runner-1 2>$null
  if ($h -eq "healthy") { break }
  Start-Sleep 2
}
"sidecar health: $h"
"testing the new token with a one-word request (costs almost nothing)..."
$raw = docker exec sbamagent-agent-runner-1 sh -c 'cd /tmp && claude -p "Reply with the single word: ok" --model claude-sonnet-5-5 --output-format json --permission-mode default --allowedTools "" 2>&1'
try { $r = $raw | ConvertFrom-Json; "is_error: $($r.is_error)   result: $($r.result)" } catch { "unreadable answer: $raw" }
"Done. Tell the assistant it finished, and what the test line said."
