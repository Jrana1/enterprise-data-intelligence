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

### How the router uses Jev (Phase 4)

One request per user question; `state` = question + (optional) dashboard context.

| Question id | Type | Purpose |
|---|---|---|
| `needs_sales`, `needs_hr`, `needs_purchasing` | Noul | Multi-label department relevance → SALES / HR / PURCHASING / MULTI_DEPARTMENT / UNKNOWN |
| `capability` | Choice: SQL, RAG, ANALYTICS, HYBRID, CLARIFICATION | Capability routing |
| `is_in_scope` | Noul | Detect unsupported questions |

Mapping is done in code with thresholds and `min_confidence`; the result is a validated `RoutingDecision` (`app/agents/routing/contracts.py`). The adapter will call the HTTP API via `httpx` (or the official SDK) behind the `Router` protocol, so it does not depend on LangChain.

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
- `EDI_EMBEDDING_MODEL__DIMENSIONS` must equal the pgvector column dimension; the ingestion service checks the actual returned length and fails fast on mismatch.
- pgvector HNSW/IVFFlat indexes on `vector` support up to 2,000 dimensions; larger models need `halfvec` or dimension reduction. Verified in Phase 5 with the chosen model.

## Cross-cutting controls

Timeouts, retry limits, token limits and per-role rate limits are configured per role. All model calls emit OpenTelemetry spans with role, provider, model, latency, token usage and outcome — never prompt text.
