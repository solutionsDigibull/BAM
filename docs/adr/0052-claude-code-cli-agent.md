# 0052 — Claude Code CLI as an optional local coding agent, with a documented exception to Bifrost-only LLM calls

- Status: Proposed
- Date: 2026-12-07
- Related: #748 (WG-0); refines 0015 and 0028; relates to 0018 (LLM wrapper) and 0026 (generated code is untrusted).

## Context
The golden rule is that LLM calls go only through the Bifrost client with an `sbam-*` alias (ADR 0015, 0018). Workflow code is written by those aliases (ADR 0028). A Claude Code CLI seat can instead write whole Sub-Skill packages in a loop of its own (read the contract, write modules, run the gates, fix), and can answer the other aliases (reviewer, test generator, SOW, breakdown). Teams want to run a complete project, from documents to a Staging Workflow, on a seat without provider API keys, for local development and pilots. That is not possible through Bifrost alone, so it needs a route that bypasses Bifrost. This ADR says exactly which calls take it, what still applies to them, and what does not.

## Decision
**Scope.** The agent is optional, off by default, and for local development and pilots only. It lives in `compose/compose.agent-runner.yaml`, an overlay that is not loaded by default and is never part of CI or a deployed environment. Deployed environments keep Bifrost for every call. Anything certified on a local sandbox stays "dev host, not production-certified" (ADR 0023).

**Three paths, and what each loses against the rule**
| Path | How it runs | Still applies | Does not apply |
|---|---|---|---|
| Aliases named in `LLM_CLI_ALIASES` (reviewer, test generator, SOW, breakdown, relevance, corrector, repo-scout) | `LlmClient._post` sends the request to the sidecar's `/v1/ask` (every tool off) and returns the same `Reply` | Schema check, re-asks, the tenant/project/build budget (metered at the CLI's nominal price), the `llm_calls` row, the Langfuse trace; the model is recorded as `claude-cli/<model>` and is never a Bifrost fallback | The call does not go through Bifrost |
| The coding agent job (`/v1/generate`, agent package mode) | The sidecar runs the CLI in a throwaway job directory with scoped file tools and the gate commands | Bounded by one job at a time and a timeout; the outcome and the files are stored on the code attempt; the generated code passes the same static checks and runs only in the sandbox (ADR 0026) | It is not an `LlmClient` call: no `llm_calls` row, outside the token budget |
| Cognee's chat calls (`cognee-gateway`) | Cognee's OpenAI-style requests go to a small gateway that forwards chat to `/v1/ask`; embeddings are forwarded to Bifrost unchanged | Embeddings stay on Bifrost with their cache and metering | Cognee chat calls are not metered by SBAM |

**Controls**
- The Claude seat token exists only in the sidecar. Workers and the gateway send a shared secret (`X-Agent-Token`, compared in constant time). The sidecar is the only container with an outbound route.
- `/v1/ask` runs with every tool disabled. `/v1/generate` allows only file tools scoped to the job directory (`Read(./in/**)`, `Edit(./out/**)`, `Write(./out/**)`, `Glob`, `Grep`) and the exact gate commands of `INTERFACE.md` section 5 through Bash (`ruff check ...`, `mypy ...`, `black ...`, each with the platform's own config in `in/gates`, which the agent cannot write). Bare `Read`, `Edit` and `Write` are not used, because a bare tool name also pre-approves paths outside the working directory; a gate command with a config the agent wrote is not allowed, because a mypy plugin would run code with the process environment.
- The CLI runs unattended (`--permission-mode dontAsk`), with the web tools and reads of `/proc`, `/sys`, `/etc` and its own home denied, and with reads and writes outside the job directory blocked. Claude Code's `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` is not used: on Linux it requires bubblewrap, and so user namespaces, and the CLI refuses to start without it; this container has no capabilities, so the exact-command Bash rules are the control instead.
- The container has a read-only root, no capabilities and a memory and process cap.
- `compose/agent-runner/selftest.py` plays a prompt injection against these controls (read the process environment, read system files, write outside the job, run a command that is not allowed, run a gate with a config of its own) and fails if the token appears in anything the CLI returned or wrote. It must pass after any change to the sidecar.
- The bundle limits of the sandbox (files, bytes per file, total bytes) are unchanged; the agent's instructions state them.

**Known residual risk.** The token is in the CLI process's own environment. Claude Code's documentation does not say whether its in-process file tools can read `/proc/self/environ`; the rules above and the self-test are the mitigation, not a proof. If the self-test ever fails, the next step is to stop giving the CLI the seat token (an authenticating proxy, after a check of the seat terms) or to move that path to an API key.

**Not decided here.** Use outside local development; an interactive question-and-answer loop between the agent and the FDE (a later ADR).

## Consequences
A whole project can run on a seat with no provider spend, and the three paths are visible and switchable (`LLM_CLI_ALIASES` empty restores Bifrost for every alias). The cost is two LLM routes to keep in step: CLI calls are serialised by the sidecar (one `/v1/ask` at a time), so large jobs such as the knowledge graph are slow; the agent job and Cognee chat are outside the SBAM budget and rely on the seat's own limits; and results are less repeatable than a pinned model behind Bifrost. Reviewers of later changes to the sidecar, its tool rules or `LLM_CLI_ALIASES` should re-run the self-test and check that this table is still true.
