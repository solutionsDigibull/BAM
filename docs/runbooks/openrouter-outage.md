# OpenRouter or the model gateway is down (E16.6)

Issue E16.6 (#145); ADR 0015 (`docs/adr/0015-llm-gateway.md`), ADR 0018 and `compose/bifrost/README.md`. **Written, not drilled.** Exercising it needs a real OpenRouter key; none was used for this page.

## What sits where

Every model call goes `worker -> Bifrost -> OpenRouter` with an alias (`sbam-ocr`, `sbam-sow`, `sbam-isatvon`, `sbam-codegen`, `sbam-testgen`, `sbam-corrector`; Cognee has `sbam-knowledge` and `sbam-embed`). The key `OPENROUTER_API_KEY` is passed to the `bifrost` container only. `LLM_PROVIDER` picks the Bifrost config: `mock` (the upstream `sbam-llm-mock`; it refuses to start in staging and production) or `bifrost` (OpenRouter, `compose/bifrost/config.bifrost.json`). Each alias has a primary and a fallback model (`compose/bifrost/aliases.json`); Bifrost falls back on 5xx, 429 and network errors.

## Symptoms

- Many `sbam.llm_calls` rows with `status = 'FAILED'` and a transport `error`, or stages that do not finish (`sbam-build-stage-stuck`).
- Worker logs show `LlmTransportError` ("Bifrost answered 429/5xx" or "<error> calling Bifrost"). The client retries a few times with backoff, then raises the retryable `LlmTransportError`, and Temporal retries the activity.
- A 4xx other than 429 is `LlmRequestRejected`: Bifrost refused the request itself (wrong alias, a model not in the key's list). Retrying does not help. It is a configuration problem, not an outage.
- `sbam-llm-cost-per-hour` fires (spend above 5 USD in an hour). Not an outage, but check it when retries loop.

## Impact

Stages that need a model wait and retry: SOW draft, ISATVON, code generation, test generation, correction, OCR, knowledge extraction. Nothing stored is lost. A SUCCEEDED call keeps its output, and a replayed activity gets it back without calling Bifrost, so a recovered run is not billed twice; identical input is served from `llm_derivatives` at zero cost. Uploads, scans and parsing (no model) continue. The opt-in budgets (`LLM_PROJECT_BUDGET_USD`, `LLM_TENANT_BUDGET_USD`) stop calls non-retryably once reached; that is a budget stop, not an outage.

## Diagnosis

```bash
C="docker compose --env-file compose/.env -f compose/compose.yaml -f compose/compose.override.yaml"
$C ps bifrost sbam-llm-mock
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:${BIFROST_PORT:-8081}/health
$C logs --tail=200 bifrost
$C exec postgres psql -U sbam -d sbam -At -c "select alias, status, left(error,80), count(*) from sbam.llm_calls where created_at > now() - interval '30 minutes' group by 1,2,3 order by 4 desc"
```

The Grafana dashboard `sbam-llm` (`compose/grafana/dashboards/sbam-llm.json`) shows latency and cost; Langfuse shows each generation.

| Evidence | Case |
|---|---|
| `bifrost` unhealthy or restarting | The gateway: `$C restart bifrost`; check the config file is mounted for the `LLM_PROVIDER` in use |
| `bifrost` healthy, upstream 5xx or timeouts for every alias | A provider outage. Check the provider's status page. Both primary and fallback failing means wait |
| 401 or 402 from upstream | The key is invalid, revoked or out of credit: replace or top up the key (Fix 3). Never paste a key into a ticket |
| 429 only | Rate limit: run fewer parallel builds, or wait; the client already backs off |
| 400 from Bifrost and no upstream call | A model is not in the key's `models` list, or the alias is wrong (`compose/bifrost/README.md`). Regenerate with `python compose/bifrost/gen_config.py` |

## Fix

1. **Wait for the provider** when it is an outage. Leave the data alone: the workflows keep retrying. Tell the FDEs which stages are delayed.
2. **Restart the gateway** if it is the faulty part: `$C restart bifrost`. The workers retry on their own.
3. **Key problems:** put the new `OPENROUTER_API_KEY` in the environment's env file (never in the repo) and recreate only the gateway: `$C up -d bifrost`.
4. **Never switch staging or production to `LLM_PROVIDER=mock`** to ride out an outage. `sbam-llm-mock` refuses to start there (`SBAM_ENV`).
5. **After recovery**, runs that used up their retries are recovered through the product (a Sub-Skill Retry, Rebuild, a document retry); see `temporal-stuck-workflow.md`.

## Verification

`curl http://127.0.0.1:${BIFROST_PORT:-8081}/health` answers 200; new `llm_calls` rows are `SUCCEEDED`; the stalled stage completes; `sbam-build-stage-stuck` clears; spend per hour is back to normal.

## Escalation

Platform owner (D1 for the Bifrost configuration, D3 for the LLM client). A leaked key is a security incident: replace the key first, then add a row to `docs/security/findings-register.md`.

## Drill (open)

Not run. It needs a staging stack on the `bifrost` profile and costs model money, so it was deliberately skipped here. A mock-only rehearsal is possible on a laptop with `LLM_PROVIDER=mock` and the mock's scenarios (`compose/bifrost/README.md`, section "The mock"); it does not prove the OpenRouter path.
