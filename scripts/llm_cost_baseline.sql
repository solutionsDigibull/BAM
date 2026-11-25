-- LLM cost baseline: where the model spend goes, from sbam.llm_calls (one row per model call,
-- re-asks and failed tries included). Read-only. How to run and read it: docs/runbooks/llm-cost-baseline.md
--
--   psql ... -v window='30 days' -f scripts/llm_cost_baseline.sql
--   psql ... -v window='30 days' -v project_id=<uuid> -f scripts/llm_cost_baseline.sql
--
-- Rows served from the derivative cache have model 'derivative-cache' and cost 0. `_fallback` is set
-- on a row when Bifrost's fallback model answered instead of the alias's primary (#1084).

\if :{?window}
\else
  \set window '30 days'
\endif
\if :{?project_id}
  \set project_filter 'AND project_id = ' :'project_id' '::uuid'
\else
  \set project_filter ''
\endif

\echo '== 1. Spend by alias, prompt and model (most expensive first)'
SELECT alias,
       prompt_id || '@' || prompt_version                                   AS prompt,
       model,
       count(*)                                                             AS calls,
       count(*) FILTER (WHERE status = 'SUCCEEDED')                         AS ok,
       count(*) FILTER (WHERE status = 'SCHEMA_INVALID')                    AS schema_invalid,
       count(*) FILTER (WHERE status = 'FAILED')                            AS failed,
       count(*) FILTER (WHERE attempt > 1)                                  AS reasks,
       sum(tokens_in)                                                       AS tokens_in,
       sum(tokens_out)                                                      AS tokens_out,
       round(sum(cost_usd), 4)                                              AS cost_usd,
       round(avg(latency_ms))                                               AS avg_ms
FROM sbam.llm_calls
WHERE created_at >= now() - :'window'::interval :project_filter
GROUP BY 1, 2, 3
ORDER BY cost_usd DESC NULLS LAST, calls DESC;

\echo '== 2. Per alias: cache hit rate, fallback rate, share of spend'
SELECT alias,
       count(*)                                                             AS calls,
       round(100.0 * count(*) FILTER (WHERE model = 'derivative-cache') / count(*), 1)
                                                                            AS cache_hit_pct,
       round(100.0 * count(*) FILTER (WHERE context_manifest ->> '_fallback' = 'true')
             / nullif(count(*) FILTER (WHERE model <> 'derivative-cache'), 0), 1)
                                                                            AS fallback_pct,
       round(sum(cost_usd), 4)                                              AS cost_usd,
       round(100.0 * sum(cost_usd) / nullif(sum(sum(cost_usd)) OVER (), 0), 1)
                                                                            AS spend_pct
FROM sbam.llm_calls
WHERE created_at >= now() - :'window'::interval :project_filter
GROUP BY alias
ORDER BY cost_usd DESC NULLS LAST;

\echo '== 3. Per Sub-Skill build (workflow build-<sub_skill>-<n>): cost of everything it asked'
SELECT temporal_workflow_id                                                 AS build,
       count(*)                                                             AS calls,
       count(DISTINCT activity_id)                                          AS activities,
       count(*) FILTER (WHERE alias = 'sbam-corrector')                     AS correction_calls,
       sum(tokens_in + tokens_out)                                          AS tokens,
       round(sum(cost_usd), 4)                                              AS cost_usd,
       min(created_at)                                                      AS started,
       max(created_at)                                                      AS last_call
FROM sbam.llm_calls
WHERE temporal_workflow_id LIKE 'build-%'
  AND created_at >= now() - :'window'::interval :project_filter
GROUP BY 1
ORDER BY cost_usd DESC NULLS LAST
LIMIT 50;

\echo '== 4. Per project: total spend and where in the pipeline it went'
SELECT project_id,
       round(sum(cost_usd), 4)                                              AS cost_usd,
       round(sum(cost_usd) FILTER (WHERE alias IN ('sbam-ocr', 'sbam-relevance')), 4)
                                                                            AS ingest_usd,
       round(sum(cost_usd) FILTER (WHERE alias IN ('sbam-knowledge', 'sbam-embed')), 4)
                                                                            AS knowledge_usd,
       round(sum(cost_usd) FILTER (WHERE alias IN ('sbam-sow', 'sbam-isatvon')), 4)
                                                                            AS plan_usd,
       round(sum(cost_usd) FILTER (WHERE temporal_workflow_id LIKE 'build-%'), 4)
                                                                            AS build_usd,
       count(*)                                                             AS calls
FROM sbam.llm_calls
WHERE created_at >= now() - :'window'::interval :project_filter
GROUP BY 1
ORDER BY cost_usd DESC NULLS LAST;
