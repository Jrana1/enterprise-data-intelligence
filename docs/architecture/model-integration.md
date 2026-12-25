# Model integration

Verified on 2026-12-09 against the TypeSafe documentation and announcement.

## Routing model: Jev (TypeSafe AI)

| Item | Verified value |
|---|---|
| Provider | TypeSafe AI ("System One" models) — https://typesafe.ai |
| Model identifier | `jev-latest` (alias). Responses report a concrete version (e.g. `jev-1.14.0`); pin that in `EDI_ROUTER_MODEL__MODEL` for reproducible evaluation |
| Access | Early access; API key from https://console.typesafe.ai/keys (`Authorization: Bearer …`) |
| Endpoint | `POST https://api.typesafe.ai/v1/systemone` with `{model, state, questions}` |
| SDKs | Python `typesafe-sdk` (`TypeSafeClient.system_one`), JS `@typesafe-ai/sdk` |
| API compatibility | **Not** an OpenAI/LangChain chat model. No text generation. Not usable via `ChatModel` |
| Structured output | Native and type-safe: `choice` (≤255 options, `probabilities`, `confidence`), `score`, `noul` (0–1 truth), `box`. Questions evaluated in parallel in one call |

### How the router uses Jev (implemented: `app/agents/routing/jev.py`)

One request per user question; `state` = question + (optional) dashboard context.

| Question id | Type | Purpose |
|---|---|---|
| `needs_sales`, `needs_hr`, `needs_purchasing` | Noul | Multi-label department relevance → SALES / HR / PURCHASING / MULTI_DEPARTMENT / UNKNOWN |
| `capability` | Choice: SQL, RAG, ANALYTICS, HYBRID, CLARIFICATION | Capability routing |
| `is_in_scope` | Noul | Detect unsupported questions |

Mapping is done in code with thresholds (`EDI_ASSISTANT__DEPARTMENT_THRESHOLD`, default 0.7; `is_in_scope` < 0.3 → clarification) and `min_confidence`; the result is a validated `RoutingDecision` (`app/agents/routing/contracts.py`). The adapter calls the HTTP API directly with `httpx` behind the `Router` protocol (no LangChain dependency), retries only 5xx/429/transport errors, and treats malformed answers as unavailable instead of guessing. `router_source` is `jev:<version reported by the API>`.

### Fallback (no silent substitution)

`EDI_ROUTER_MODEL__FALLBACK`:
- `fail_closed` (default): Jev unavailable / not configured / below confidence → `UNKNOWN` + `CLARIFICATION`; the user is asked to rephrase or pick a department.
- `specialist_llm` (opt-in): uses the configured answer model with structured output and the same `RoutingDecision` schema. `router_source="fallback:<provider>/<model>"` is recorded in the response metadata, traces and Agent Monitoring.

## Specialist models: Mistral

- Integration through LangChain (`langchain-mistralai` `ChatMistralAI`, which supports `with_structured_output`) for Mistral's hosted API; self-hosted Mistral weights can be served via an OpenAI-compatible server (vLLM/Ollama) using a provider value such as `openai_compatible`.
- Separate settings per role: `EDI_SQL_MODEL__*`, `EDI_RAG_MODEL__*`, `EDI_ANSWER_MODEL__*` (provider, model, base_url, api_key, temperature, max_tokens, timeout, retries, requests_per_minute).
- Model IDs are intentionally left empty in `.env.example`: choose from the provider's current list. Structured-output support of the chosen model is verified by an integration test before Phase 3 completes.

## Embeddings

- Configured independently (`EDI_EMBEDDING_MODEL__*`); the generative model is not assumed to embed.
- Implemented with `mistral-embed` (1024 dimensions) through a small async client for Mistral's `/v1/embeddings` endpoint (`app/rag/embeddings/factory.py`, retries on 5xx/429/transport errors). `MistralAIEmbeddings` from LangChain is not used: it downloads a Hugging Face tokenizer at start-up and rejects a substitute. Batches are sized by characters (≤ 20,000 characters, ≤ 64 texts), which stays under Mistral's 16k-token request limit.
- `EDI_EMBEDDING_MODEL__DIMENSIONS` must equal the Azure AI Search vector field; every returned vector is checked and a mismatch fails fast. Changing the model requires `--recreate-index` and re-ingestion ([ADR 0005](adr/0005-azure-ai-search-and-document-intelligence.md)).

## Specialist model usage (implemented)

`EDI_RAG_MODEL__*` serves the department agents (relevance grading, query rewriting, grounded answers — all via `with_structured_output`); `EDI_ANSWER_MODEL__*` rewrites follow-up questions and combines multi-department answers. `.env.example` defaults both to `mistral-small-latest`; any Mistral model with function calling works.

`EDI_SQL_MODEL__*` serves the Text-to-SQL agents through tool calling (`bind_tools`: `run_sql`, `describe_tables`, `search_examples`, `propose_chart`; see [text-to-sql.md](text-to-sql.md)). Verified with `mistral-large-4-0` (reasoning blocks are removed before messages are stored or sent back to the model).

Verified on 2026-12-23 with `mistral-large-4-0` and `jev-1.14.0` (live run against real handbook chunks):

- `mistral-large-4-0` is a reasoning model. Plain completions return content blocks (`thinking`, then `text`); structured output works normally. `visible_text()` (`app/agents/shared/llm.py`) keeps only `text` blocks for answers, stored messages and streamed tokens, so model reasoning never reaches users (tested).
- Latency with this model for every role: about 12 s for a single-department answer and 30–85 s for a two-department comparison (each agent grades and answers, then the answers are combined). A smaller non-reasoning model for `EDI_RAG_MODEL__*` (grading/rewriting) is the main lever.
- Department relevance is asked as "user_question asks, *at least in part*, about a topic owned by this department" with true/false criteria. The earlier wording ("answering requires knowledge owned by …") gave ~0.6 to each half of a two-department question, below the 0.7 threshold; the new wording gave 0.97 to both, while single-department questions stayed clear (8 hand-written questions, not a formal evaluation).
- When several departments are dispatched, each agent is told which other departments answer the rest and answers only its own part.

## Evaluation judge

`EDI_EVALUATION_MODEL__*` configures the LLM-as-judge for offline evaluation (`app/evaluation`, RAGAS). It is never used to answer users. RAGAS 0.4 needs an OpenAI-compatible client, so `BASE_URL` is required (Mistral: `https://api.mistral.ai/v1`). Use a different, non-reasoning model than the RAG/answer models (verified with `mistral-medium-latest` judging `mistral-large-4-0`) and leave room for long answers (`MAX_TOKENS=8192`). See [evaluation](../evaluation/README.md).

## Guard model

`EDI_GUARD_MODEL__*` (Mistral via LangChain, structured output `GroundednessVerdict`) checks at
runtime whether an answer is supported by its cited passages and result tables (output guardrail,
see [guardrails.md](guardrails.md)). It is a separate role: without it the check is off and
`Assistant ready` logs `groundedness_check: false`; no other model is substituted. Verified with
`mistral-medium-latest`. Prompt Shields (Azure AI Content Safety) is a classifier service, not a
chat model, and is configured with `EDI_CONTENT_SAFETY__*`.

## Cross-cutting controls

Timeouts, retry limits, token limits and per-role rate limits are configured per role. All model calls emit OpenTelemetry spans with role, provider, model, latency, token usage and outcome — never prompt text.
