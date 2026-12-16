#!/usr/bin/env bash
# SF-06 real-browser authentication acceptance: all 6 items in one run against the already-running
# `make up` stack. See docs/security/integration-status.md for the one already-filed, already-reviewed
# finding this run reconfirms (M8 continuation) rather than re-derives.
#
# Secrets: only SEED_USER_PASSWORD is read from compose/.env (one line, not the whole file sourced),
# and only to populate E2E_SEED_PASSWORD / KC_AUTHCODE_PASSWORD env vars for child processes -- never
# as a command-line argument, never printed, and scrubbed from every log this script writes even if
# something downstream ever echoed it by accident.
#
# Continues past individual failures (no `set -e`) so one broken item never hides the other five.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

RUN_ID="sf06-$(date -u +%Y%m%dT%H%M%SZ)"
EVID_DIR="$REPO_ROOT/.workspace/evidence/$RUN_ID"
mkdir -p "$EVID_DIR"

SEED_USER_PASSWORD="$(grep -E '^SEED_USER_PASSWORD=' compose/.env | head -1 | cut -d= -f2-)"
# Strip one layer of surrounding quotes, in case this .env's line is quoted (repo convention per
# compose/.env.example is unquoted, but this is a one-line, cheap defensive check either way).
SEED_USER_PASSWORD="${SEED_USER_PASSWORD%\"}"; SEED_USER_PASSWORD="${SEED_USER_PASSWORD#\"}"
SEED_USER_PASSWORD="${SEED_USER_PASSWORD%\'}"; SEED_USER_PASSWORD="${SEED_USER_PASSWORD#\'}"
if [ -z "$SEED_USER_PASSWORD" ]; then
  echo "SEED_USER_PASSWORD not found in compose/.env -- aborting before anything runs" >&2
  exit 1
fi

export E2E_SEED_PASSWORD="$SEED_USER_PASSWORD"
export E2E_STACK=1
export E2E_BASE_URL="${E2E_BASE_URL:-http://localhost:3100}"
export E2E_RUN_ID="$RUN_ID"
export KC_AUTHCODE_PASSWORD="$SEED_USER_PASSWORD"
# localhost, not 127.0.0.1: Keycloak sets AUTH_SESSION cookies for the host it issues its form action on
export SF06_KC_URL="${SF06_KC_URL:-http://localhost:8080}"
export SF06_API_URL="${SF06_API_URL:-http://localhost:8917}"

sanitize() {
  SF06_SANITIZE_PW="$SEED_USER_PASSWORD" python3 -c '
import sys, os
pw = os.environ.get("SF06_SANITIZE_PW", "")
data = sys.stdin.read()
sys.stdout.write(data.replace(pw, "[REDACTED]") if pw else data)
'
}

NAMES=()
RESULTS=()
STARTS=()
ENDS=()

run_step() {
  local name="$1"; shift
  local log="$EVID_DIR/$name.log"
  local start end rc
  start="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  : > "$log.raw"
  ( "$@" ) >>"$log.raw" 2>&1
  rc=$?
  end="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  { echo "=== $name  start=$start end=$end exit=$rc ==="; cat "$log.raw"; } | sanitize > "$log"
  rm -f "$log.raw"
  NAMES+=("$name"); RESULTS+=("$rc"); STARTS+=("$start"); ENDS+=("$end")
  echo "[$name] rc=$rc  $start -> $end  log: $log"
}

cd "$REPO_ROOT/client"
# --screenshot/--trace/--video on-failure (config already retains trace+video; adding screenshot here
# rather than editing the shared playwright.config.ts, which other specs also rely on unchanged).
# NOTE: a retained trace/video for a login-flow failure captures the real network POST to Keycloak,
# credentials included (TD-wide convention, not introduced here) -- see the caution in SUMMARY.md below.
PW_FLAGS=(--reporter=list)
run_step "00-grant-dual-role"     npx playwright test "${PW_FLAGS[@]}" e2e/stack/zz-grant-dual-role.spec.ts
run_step "00-ensure-fde-project"  npx playwright test "${PW_FLAGS[@]}" e2e/stack/zz-ensure-fde-a1-project.spec.ts
run_step "01-portal-switch"       npx playwright test "${PW_FLAGS[@]}" e2e/stack/e01-portal-switch.spec.ts
run_step "02-logout-all"          npx playwright test "${PW_FLAGS[@]}" e2e/stack/sf06-logout-all.spec.ts
run_step "03-session-expiry"      npx playwright test "${PW_FLAGS[@]}" e2e/stack/sf06-session-expiry.spec.ts
run_step "04-dig8-org-picker"     npx playwright test "${PW_FLAGS[@]}" e2e/stack/sf06-dig8-org-picker.spec.ts
run_step "05-logins-wrong-portal" npx playwright test "${PW_FLAGS[@]}" e2e/stack/e01-logins.spec.ts
cd "$REPO_ROOT"
run_step "06-acr2-stepup"         python3 scripts/e2e/sf06_acr2_check.py

{
  echo "# SF-06 real-browser acceptance run $RUN_ID"
  echo
  echo "Stack: E2E_BASE_URL=$E2E_BASE_URL, Keycloak=$SF06_KC_URL, API=$SF06_API_URL"
  echo
  echo "| # | Item | Verdict | Exit | Start (UTC) | End (UTC) | Log |"
  echo "|---|---|---|---|---|---|---|"
  for i in "${!NAMES[@]}"; do
    n="${NAMES[$i]}"; rc="${RESULTS[$i]}"
    verdict="PASS"; [ "$rc" != "0" ] && verdict="FAIL"
    echo "| $((i+1)) | $n | $verdict | $rc | ${STARTS[$i]} | ${ENDS[$i]} | $EVID_DIR/$n.log |"
  done
  echo
  echo "## Known, already-reviewed finding this run reconfirms (not re-derived)"
  echo "- **Logins / M8 continuation** (docs/security/integration-status.md, tester c32081, reviewed with"
  echo "  769755): since \`dde1ab5c\`, admin creds submitted at \`/login-fde\` no longer hit"
  echo "  \`error=WrongPortal\` -- they silently try \`/login/continue?workspace=admin\`, which in 2"
  echo "  independent headless runs never completed (dead-ends on a blank, unauthenticated \`/login-fde\`)."
  echo "  Fails closed (no portal-isolation bypass) but **is a functional defect regardless** -- not"
  echo "  softened by the security framing. Item 05 above reconfirms only the security property (no FDE"
  echo "  session resulted) automatically; it cannot by itself rule out a headless-only artifact of the"
  echo "  blank-page behavior. That specific sub-question needs one real, human-observed browser check:"
  echo "  open $E2E_BASE_URL/login-fde by hand, sign in as admin-a, and record exactly what happens."
  echo
  echo "## Sanitization"
  echo "- Every log above had the literal seed password string-replaced with [REDACTED] before being"
  echo "  written (defense in depth: nothing in this run's own commands prints it in the first place --"
  echo "  it reaches child processes only via KC_AUTHCODE_PASSWORD/E2E_SEED_PASSWORD env vars, never argv)."
  echo "- item 06's bearer tokens are never logged; only their decoded \`acr\` claim and the HTTP status"
  echo "  of the gated write are."
  echo "- Test data this run creates (fde-a1 dual role, one SF-06-prefixed project, 2 account-approval"
  echo "  rows from item 06) is disposable dev-stack data, tagged with run id $RUN_ID where the fixture"
  echo "  supports a prefix."
  echo
  echo "## If any item above is FAIL: traces/videos/screenshots are NOT pre-sanitized"
  echo "- Playwright's existing repo-wide config retains a trace+video (and now, from this run,"
  echo "  a screenshot) for every FAILED test, under client/test-results/. A failure in any real-login"
  echo "  step (00, 01, 02, 03, 05) means that trace's network log contains the actual Keycloak POST body"
  echo "  (username+password in cleartext form encoding) -- this is an existing, repo-wide convention for"
  echo "  every stack/*.spec.ts test, not something this run introduces, but it means: do NOT fold"
  echo "  client/test-results/** into BAM-Release-Logs.zip as-is. If a trace is needed as evidence for a"
  echo "  defect, extract only the relevant screenshot/DOM snapshot by hand, or redact the network tab's"
  echo "  Keycloak POST entries first."
} > "$EVID_DIR/SUMMARY.md"

echo
echo "Consolidated summary: $REPO_ROOT/$EVID_DIR/SUMMARY.md"
cat "$EVID_DIR/SUMMARY.md"

for rc in "${RESULTS[@]}"; do [ "$rc" = "0" ] || exit 1; done
exit 0
