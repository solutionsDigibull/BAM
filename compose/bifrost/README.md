# Bifrost aliases and the mock LLM (E1.15)

Callers send `model: "sbam-sow"` (one of the aliases in `aliases.json`) to Bifrost at
`http://bifrost:8080/v1/chat/completions`. Nothing else is accepted.

Cognee, inside `worker-knowledge`, has two aliases of its own (#78, #259): `sbam-knowledge` for graph
extraction (chat) and `sbam-embed` for embeddings (`/v1/embeddings`). It sends them as `openai/sbam-knowledge`
and `openai/sbam-embed`; LiteLLM strips the `openai/` prefix, so Bifrost sees the bare alias. `sbam-embed`
falls back to the same model, because another embedding model would change the vector size.

| `LLM_PROVIDER` | Bifrost config mounted | Upstream |
|---|---|---|
| `mock` (default, CI) | `config.mock.json` | `sbam-llm-mock` (internal network, no key) |
| `bifrost` | `config.bifrost.json` | OpenRouter, key from `OPENROUTER_API_KEY` (bifrost container only) |
| `openai` | `config.openai.json` | OpenAI directly (#1082), key from `OPENAI_API_KEY` (bifrost container only) |

App code never changes between modes: it always sends an `sbam-*` alias, and the mounted config decides where it
goes. Switching restarts Bifrost only (`make up` picks up the new mount).

### OpenAI directly (`LLM_PROVIDER=openai`)

Why: OpenRouter top-ups take about two days to land, and while the balance is low OpenRouter answers 402 and the
call falls back to the cheaper model, so quality changes without an error. OpenAI is billed directly.

- In `compose/.env`: `LLM_PROVIDER=openai` and `OPENAI_API_KEY=<key>`. Only Bifrost receives the key.
- Models: every alias uses its own `openai/...` models with the prefix stripped (`gpt-4o`, `gpt-4o-mini`). An alias
  whose models are not OpenAI's has an `"openai": {"primary", "fallback"}` override in `aliases.json`; today that is
  `sbam-knowledge` (Gemini/Claude on OpenRouter, `gpt-4o-mini` → `gpt-4o` on OpenAI). The generator fails if an
  alias would send a non-OpenAI model to OpenAI.
- `sbam-embed` stays `text-embedding-3-small` in every mode: another model would change the 1536-dimension vectors.
- Switching provider changes `sbam-knowledge`'s model, so the next knowledge build of a project resets and rebuilds
  its graph once (`knowledge/build.py` fingerprints `LLM_PROVIDER`).
- 429s: a rate-limited primary falls back to the other OpenAI model (the same account, so it may be limited too);
  the LLM client then retries `LLM_TRANSPORT_ATTEMPTS` times with backoff and Temporal retries the activity. A big
  knowledge build on a low OpenAI tier can therefore be slow rather than fail.
- **Roll back to OpenRouter:** `LLM_PROVIDER=bifrost` (with `OPENROUTER_API_KEY` set), then `make up`.

## Change a model or add an alias

Edit `aliases.json`, then `python compose/bifrost/gen_config.py`. Commit the three generated configs. A unit
test fails when they drift (`--check`).

## How it works (Bifrost v2.2.6)

- Bifrost has no "alias" key. Each alias is a **routing rule** (`model == "sbam-sow"` → primary model, with the
  fallback model in `fallbacks`). Fallbacks run on 5xx, 429 and network errors. `priority` must be unique per rule.
- Routing rules belong to Bifrost's governance module, which needs the **config store**. It is a SQLite file inside
  the container, rebuilt from the JSON on every start (`source_of_truth: config.json`).
- The provider key's `models` list holds only the primary and fallback ids, so `gpt-4o` or
  `openrouter/openai/gpt-4o` fail in Bifrost with a 400 and no upstream call.
- `enforce_auth_on_inference` is `false`: Bifrost is reachable only from the internal network and from
  `127.0.0.1`. Virtual keys per consumer (ADR 0001) are a later issue.
- Bifrost forwards the model id and the body `metadata`, not request headers. The mock therefore gets the alias
  from the model id (`sbam-sow-primary`, `sbam-sow-fallback`) and the prompt from `metadata.prompt_id`. In
  `bifrost` mode the real models receive `metadata` too, so pass `prompt_id` only when you need a fixture.

## The mock (`compose/docker/llm-mock/server.py`)

- Fixtures: `server/tests/llm-mock/<alias>/*.json` with `prompt_id`, `input_hash` (sha256 of the canonical
  `messages`), the recorded `messages` and `response` (JSON) or `response_text`. An unseen input is a 422
  `MOCK_FIXTURE_MISSING` whose message gives the hash to record. Same input, same bytes.
- Scenarios, per call with `metadata.mock_scenario` or for an alias with `PUT /__mock/scenario` from inside the
  network: `ok`, `schema_invalid`, `schema_invalid:N` (invalid for the first N calls of a prompt, then valid),
  `timeout`, `5xx` (primary model only), `5xx_all`. A re-ask adds an assistant and a user turn; the mock counts
  the assistant turns and finds the fixture by the original prompt, so re-asks work without new fixtures.
- Callers re-ask with `sbam_workers.llm.reask.run_structured` (E1.15-T05): at most 3 re-asks, errors only in the
  re-ask message, then `SchemaInvalidAfterRetries`. It takes any async caller, so the E6.1 Bifrost client reuses it.
- It refuses to start with `LLM_PROVIDER=mock` when `SBAM_ENV` is `staging` or `production`.
- Cognee's aliases need no fixtures (`"mock": "generated"` and `"kind": "embedding"` in `aliases.json`):
  - `sbam-knowledge` answers an unseen input with JSON built from the schema the caller sends (in
    `response_format`, or the ```json block LiteLLM puts in the system prompt). A knowledge-graph schema gets the
    input's capitalised words and codes as nodes, linked in order; no schema gets the plain answer `test`
    (Cognee's connection check).
  - `sbam-embed` is served on `/v1/embeddings`: one unit vector per input, hashed from its words (same text, same
    vector; shared words, close vectors). Size: `dimensions` in the request, else `LLM_MOCK_EMBEDDING_DIMENSIONS`
    (1536).
  - The scenarios apply to both. A real Cognee `cognify` therefore runs free in CI and on laptops.
- Derived modes (#914, WG-33), so a build runs from upload to its bundle on the mock without recorded fixtures, which go stale
  whenever a prompt changes. An unseen prompt is answered from the data blocks in it (a pure function of the prompt;
  a recorded fixture still wins; any other `prompt_id` on the alias still needs one):
  - `"mock": "isatvon"` (`sbam-isatvon`): `isatvon-macros` gives one Macro Skill per SOW module, `isatvon-sub-skills`
    one valid ISATVON 1.4 Sub-Skill per feature (`fresh_state_parameters` is always `[]`).
  - `"mock": "codegen"` (`sbam-codegen`): `codegen-bodies` gives bodies that return what the loop's gates compare with
    and append the handoff row, `schema-ddl` a `CREATE TABLE` per requested table, `ui-copy` plain text from the
    Sub-Skills' own instructions.
  - `"mock": "testgen"` (`sbam-testgen`): three cases from the input schema (all inputs filled, an empty text
    input that escalates, a long text), matching the bodies of the `codegen` mode.
  - `"mock": "corrector"` (`sbam-corrector`, `correct-code`): the bodies of the `codegen` mode for the Sub-Skill in the
    prompt; `"mock": "reviewer"` (`sbam-reviewer`): a pass with no finding; `"mock": "relevance"` (`sbam-relevance`):
    HIGH, MEDIUM or LOW by the share of the goal's words the document holds; `"mock": "repo-scout"` (`sbam-repo-scout`):
    one score per candidate by the share of its words the goal and the Sub-Skill hold (the choose-a-repo step of every
    build asks it). The `change-note` prompt is not on the default build path and still needs fixtures.
- `sbam-sow`, `sbam-isatvon` and `sbam-ocr` fixtures are real (the first two validate against `SowDocument` and
  `SubSkill`). `sbam-codegen`, `sbam-testgen` and `sbam-corrector` use a placeholder shape because their output
  contracts are not in `server/contracts` yet. Replace them when the contracts land.
