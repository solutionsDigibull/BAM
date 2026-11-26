# Swapping the LLM provider

Moving SBAM from one model provider to another (OpenAI, Claude, Gemini, NVIDIA NIM, anything Bifrost
fronts) is a **Bifrost config change. No worker, adapter or LangGraph code changes.** Code only ever sends an
`sbam-*` alias to Bifrost (`LlmClient.run`, and `BifrostChatModel` for LangGraph, ADR 0047). Bifrost's routing
rule for that alias decides which provider and model answer.

```
worker / LangGraph node ──model="sbam-sow"──▶ Bifrost ──routing rule──▶ provider/model + API key
```

## Where the config comes from (read this before editing)

The three Bifrost configs in `compose/bifrost/` are **generated**, not hand-written:

| You change | Then run | Result |
|---|---|---|
| `compose/bifrost/aliases.json` (alias → `primary` / `fallback`) | `python compose/bifrost/gen_config.py` | rewrites `config.mock.json`, `config.bifrost.json`, `config.openai.json` |

A unit test (`gen_config.py --check`) fails when a committed config drifts from `aliases.json`. So:

- **Committing a swap** is a change to `aliases.json` and `gen_config.py` (which maps a mode to a provider block).
  That is Compose territory (D2 owns `compose/**`): get a D2 review.
- **Trying a provider on your laptop** can be done by hand-editing the mounted config, but never commit that:
  CI's drift check will fail it.

The recipes below show the **resulting JSON** (the `providers.<name>` block and the alias's routing rule), which is
what Bifrost reads, whichever way you produce it.

## Anatomy of a swap

Two things in the Bifrost config, plus one environment variable on the **Bifrost container only** (never the workers):

```jsonc
{
  "providers": {                                   // 1. who you can talk to, and with which key
    "<provider>": {
      "keys": [{ "name": "sbam", "value": "env.<PROVIDER>_API_KEY",
                 "models": ["<model-id>", "<fallback-id>"],   // only the ids you route to
                 "weight": 1.0 }],
      "network_config": { "max_retries": 1 }
    }
  },
  "governance": { "routing_rules": [{              // 2. which alias goes where
    "id": "alias-sbam-sow", "name": "sbam-sow",
    "cel_expression": "model == \"sbam-sow\"",
    "targets":   [{ "provider": "<provider>", "model": "<model-id>", "weight": 1 }],
    "fallbacks": ["<provider>/<fallback-id>"],     // tried on 5xx / 429 / network errors
    "enabled": true, "priority": 1                 // priority must be unique per rule
  }] }
}
```

To swap an alias, add the `providers` block, then change that alias's `targets[].provider/model` (and its
`fallbacks`). The alias name never changes, so no caller notices.

## Recipes

> **Verification status.** The `openai` and `openrouter` shapes below are the ones this repo already runs
> (`config.openai.json`, `config.bifrost.json`). The `anthropic`, `gemini` and `nvidia` blocks follow Bifrost's
> provider schema but **have not been run in this repo**. Before relying on one, point a single low-risk alias at
> it and send a request (see "Check it works"). Model ids change: take the current id from the provider.

### OpenAI (key: `OPENAI_API_KEY`)

Already wired: `LLM_PROVIDER=openai` mounts `config.openai.json`. See `compose/bifrost/README.md`
("OpenAI directly"). The shape:

```json
"providers": { "openai": { "keys": [{ "name": "sbam", "value": "env.OPENAI_API_KEY",
  "models": ["gpt-4o", "gpt-4o-mini", "text-embedding-3-small"], "weight": 1.0 }],
  "network_config": { "max_retries": 1 } } }
```
```json
"targets": [{ "provider": "openai", "model": "gpt-4o", "weight": 1 }], "fallbacks": ["openai/gpt-4o-mini"]
```

### Anthropic / Claude (key: `ANTHROPIC_API_KEY`)

```json
"providers": { "anthropic": { "keys": [{ "name": "sbam", "value": "env.ANTHROPIC_API_KEY",
  "models": ["claude-haiku-5.5"], "weight": 1.0 }], "network_config": { "max_retries": 1 } } }
```
```json
"targets": [{ "provider": "anthropic", "model": "claude-haiku-5.5", "weight": 1 }], "fallbacks": []
```

### Google Gemini (key: `GEMINI_API_KEY`; or Vertex)

```json
"providers": { "gemini": { "keys": [{ "name": "sbam", "value": "env.GEMINI_API_KEY",
  "models": ["gemini-3.8-flash"], "weight": 1.0 }], "network_config": { "max_retries": 1 } } }
```
```json
"targets": [{ "provider": "gemini", "model": "gemini-3.8-flash", "weight": 1 }], "fallbacks": []
```

For Vertex AI use the `vertex` provider instead; its key carries a project, region and service-account credentials
rather than a bare API key (Bifrost's `vertex_key_config`). Check Bifrost's docs for that block.

### NVIDIA NIM (key: `NVIDIA_API_KEY`, OpenAI-compatible)

NVIDIA's hosted API speaks the OpenAI wire format, so it is added as a **custom provider** based on `openai`
with NVIDIA's base URL (Bifrost's custom-provider mechanism, also used for any other OpenAI-compatible endpoint,
including a self-hosted vLLM or Ollama):

```json
"providers": { "nvidia": {
  "keys": [{ "name": "sbam", "value": "env.NVIDIA_API_KEY",
             "models": ["meta/llama-3.3-70b-instruct"], "weight": 1.0 }],
  "network_config": { "base_url": "https://integrate.api.nvidia.com", "max_retries": 1 },
  "custom_provider_config": { "base_provider_type": "openai" } } }
```
```json
"targets": [{ "provider": "nvidia", "model": "meta/llama-3.3-70b-instruct", "weight": 1 }], "fallbacks": []
```

### Passing the key

Put the key in `compose/.env` (git-ignored) as the variable the config names (`env.ANTHROPIC_API_KEY`, ...) and make
sure Compose forwards it to the **bifrost** service only. Add the variable, with a comment and an empty default, to
`compose/.env.example` (D2). Secrets never go in the config file or the workers' environment.

## Things a swap does not make safe by itself

- **`sbam-embed` stays on one embedding model.** Another model changes the vector size and breaks stored vectors
  (the README already pins `text-embedding-3-small`). Do not swap it casually.
- **`sbam-ocr` needs a vision-capable model**, and every structured alias (`sbam-sow`, `sbam-isatvon`,
  `sbam-codegen`, ...) needs one that follows a strict JSON schema; the client re-asks a bounded number of times and
  then fails the activity. A weaker model shows up as `SchemaInvalidAfterRetries`, not as a config error.
- **Cognee's aliases** (`sbam-knowledge`, `sbam-embed`) are separate and set in Compose; changing the provider changes
  the knowledge model, so a project's next knowledge build rebuilds its graph once.
- Costs: Bifrost reports a cost only for providers it prices; otherwise set `LLM_PRICE_USD_PER_MTOK` for the alias,
  or the USD budgets refuse that alias after its first call.

## Check it works

From inside the Compose network (or `127.0.0.1` on the Bifrost port), after `make up` restarts Bifrost:

```bash
curl -s http://bifrost:8080/v1/chat/completions -H 'content-type: application/json' \
  -d '{"model":"sbam-testgen","messages":[{"role":"user","content":"Reply with the word ok"}]}'
```

The reply's `model` field is the model that actually answered; a different one from your primary means Bifrost
used the fallback. Then run one real activity on a scratch project before moving the other aliases.

## Roll back

Restore the previous config (or `LLM_PROVIDER=bifrost` / `openai` for the two built-in modes) and `make up`. Only
Bifrost restarts.
