# LLM cost baseline

Use this runbook to find out where the model spend goes before changing prompts, models or routing.
The query is `scripts/llm_cost_baseline.sql`. It reads only `sbam.llm_calls`, which has one row per model call,
including re-asks and failed transport tries.

## Run it

Laptop (Compose stack up):

```bash
# the last 30 days, every project
MSYS_NO_PATHCONV=1 docker exec -i sbam-postgres-1 psql -U postgres -d sbam < scripts/llm_cost_baseline.sql

# a window and one project
MSYS_NO_PATHCONV=1 docker exec -i sbam-postgres-1 psql -U postgres -d sbam \
  -v window='7 days' -v project_id=<project uuid> < scripts/llm_cost_baseline.sql
```

On a VM, run the same command over Netbird SSH as the `sbam` database user. The query writes nothing.

## Read it

| Section | What it tells you | Look for |
|---|---|---|
| 1. By alias, prompt and model | Spend, tokens, re-asks and failures for each prompt version and each model that answered | The top rows hold most of the spend. A high `reasks` or `schema_invalid` means the prompt or schema is costing money |
| 2. Per alias | Cache hit rate, fallback rate, share of spend | `fallback_pct` > 0 on `sbam-codegen`, `sbam-sow` or `sbam-isatvon` means gpt-4o-mini wrote that output (#1084) |
| 3. Per Sub-Skill build | Cost of one `build-<sub_skill>-<n>` workflow, including FDE retries | `correction_calls` against `cost_usd`: the correction loop is the expected build-phase cost driver |
| 4. Per project | Total spend split into ingest, knowledge, plan (SOW and ISATVON) and build | The phase to optimise first |

The derivative cache serves some rows (`model = derivative-cache`, cost 0). They count as calls but cost nothing.
A cost of 0 on a real model row means Bifrost reported no cost and `LLM_PRICE_USD_PER_MTOK` was not set.
When a budget is set, that alias is refused. See `server/workers/sbam_workers/llm/budget.py`.

## Before optimising

1. Run one representative project end to end on the real provider. The run needs to reach certification, because the
   build phase has not been measured yet. Note the spend from section 4.
2. Pick the changes from the sections above, not from estimates.
3. After each change, run the eval gate (`uv run python -m sbam_workers.evals.gate --task <task>`) and the same
   project again. Compare sections 1 and 3.

Spend limits: staging and prod default to build $5, project $50 and tenant $500 (`LLM_*_BUDGET_USD`, set in
`compose/compose.{staging,prod}.yaml`). On laptops they stay empty.
