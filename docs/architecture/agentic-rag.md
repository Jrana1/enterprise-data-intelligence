# Agentic RAG assistant

Status: implemented (backend, API and the frontend Assistant page `frontend/src/pages/Assistant`:
streamed progress with a step list, token-by-token answers with a Stop button, citation chips with
a source popover, clarification choices, error references). Data questions are answered by the
Text-to-SQL agents dispatched by capability (SQL/ANALYTICS, HYBRID together with the document
agent), see [text-to-sql.md](text-to-sql.md). Answers are rendered as GitHub-flavoured Markdown with `react-markdown` + `remark-gfm`:
raw HTML is skipped, images are dropped and model-written links are shown as plain text; only
`https://` source URLs from index metadata become links. Answers contain no sources list — the
citation chips carry the sources. Decisions:
[ADR 0005](adr/0005-azure-ai-search-and-document-intelligence.md),
[ADR 0006](adr/0006-langgraph-agentic-rag-orchestration.md).

## Components

```mermaid
flowchart LR
  api[FastAPI /api/v1/assistant] --> svc[AssistantService]
  svc --> graph[LangGraph orchestrator]
  graph -->|Noul/Choice| jev[[Jev - TypeSafe System One]]
  graph --> agents[Sales / HR / Purchasing RAG subgraphs]
  agents --> retr[DepartmentRetriever]
  retr -->|mistral-embed| emb[[Mistral embeddings]]
  retr -->|hybrid + ACL pre-filter| search[(Azure AI Search)]
  agents -->|grade / rewrite / answer| mistral[[Mistral chat]]
  graph --> ckpt[(Checkpointer + store: memory or PostgreSQL)]
  ingest[ingest_corpus CLI] -->|pages 1-2, images| di[[Azure Document Intelligence]]
  ingest -->|pages 3+, Office/HTML| docling[[Docling - local]]
  ingest --> emb
  ingest -->|admin credentials| search
```

## Orchestrator graph

```mermaid
flowchart TD
  START --> input_guard{input_guard - PII, Prompt Shields}
  input_guard -->|blocked| refuse
  input_guard --> intake
  intake -->|first turn| route
  intake -->|follow-up| contextualize --> route
  route --> authorize{authorize - code}
  authorize -->|unclear| clarify[clarify - interrupt]
  authorize -->|no access / cross-department not allowed| refuse --> END
  authorize -->|Send per authorized department| sales_agent & hr_agent & purchasing_agent
  clarify -->|departments chosen| authorize
  clarify -->|rephrased, checked like a question| route
  clarify -->|cancelled or blocked| refuse
  sales_agent & hr_agent & purchasing_agent --> synthesize[synthesize - deferred]
  synthesize --> output_guard[output_guard - groundedness, PII masking, history] --> END
```

Guardrails (input/output checks, budgets) are described in [guardrails.md](guardrails.md).

Each department agent is a compiled subgraph:

```mermaid
flowchart LR
  prepare --> retrieve --> grade
  grade -->|sufficient or out of attempts| generate --> END
  grade -->|insufficient| rewrite --> retrieve
```

| Node | Responsibility | Model |
|---|---|---|
| `input_guard` | PII policy (redact or block) and Prompt Shields on the question; blocked questions are refused and never stored | Prompt Shields |
| `intake` | Append the question to the conversation, reset per-turn state | — |
| `contextualize` | Rewrite follow-ups into a standalone question (only when there is history) | answer model, structured |
| `route` | Department relevance (Noul per department) + capability (Choice); Jev answers cached per question | Jev (fallback per policy) |
| `authorize` | Intersect routed departments with the principal's; >1 department needs `analytics:cross_department`; dispatch with `Send` | — |
| `clarify` | `interrupt()` with the departments the user can read; resume with a choice or a rephrased question (checked by the input guardrails) | — |
| `refuse` | Fixed refusal / clarification texts | — |
| `<dept>.retrieve` | First search: the question plus model-written variants (multi-query), each a department-scoped hybrid search, fused with reciprocal rank fusion; the earliest year in the question filters out documents dated before it. Later attempts: the rewritten query. Retrieved passages are screened by Prompt Shields | RAG model (variants), embeddings |
| `<dept>.grade` | Which retrieved documents are relevant, and are they sufficient | RAG model, structured |
| `<dept>.rewrite` | New search query when evidence is insufficient | RAG model, structured |
| `<dept>.generate` | Markdown answer only from documents with `[n]` citations; `answered` only if a valid citation remains, else `insufficient_evidence` | RAG model, streamed text |
| `synthesize` | One department: its answer as-is. Several: combine (streamed), then drop unknown citation markers | answer model |
| `output_guard` | Groundedness check against the cited passages and result tables, PII masking, then the answer is stored in the history | guard model, structured |

### Multi-query retrieval and year filter

`app/rag/retrieval/multi_query.py`. The RAG model writes up to `EDI_ASSISTANT__MULTI_QUERY - 1`
alternative queries (synonyms, formal terms, spelled-out abbreviations); the question and the
variants run in parallel through the full hybrid search (access filter, semantic re-ranking) and
the lists are fused with reciprocal rank fusion (`k = 60`), keeping `EDI_ASSISTANT__FUSED_TOP_K`
passages for grading. Unusable variant output falls back to the question alone.

Chunks carry `year` (the explicit `year` in the document metadata, else the first date in the
title or file name, e.g. SEC filing dates or CUAD contract dates; handbooks are undated) and
`version`. When a question names a year, documents dated **before the earliest year mentioned**
are skipped and undated ones stay (`(year ge Y or year eq null)`); there is no upper bound
because reports describe earlier years (a 10-K filed in 2025 reports notes issued in 2022).
Questions with an upper bound (*before / until / prior to / up to / through / pre-* a year) get
no filter. If the filtered search finds nothing, it runs again without the filter.

### LangGraph features in use

| Feature | Where |
|---|---|
| Typed state, reducers (`add_messages`, resettable list for parallel results), input/output schemas | `orchestration/state.py`, department agent schemas |
| Runtime context (`Runtime[AgentContext]`: principal + services, not checkpointed) | all nodes |
| Conditional edges and `Command(goto=..., update=...)` routing | `intake`, `authorize`, `clarify` |
| `Send` fan-out to parallel subgraphs | `authorize` → `*_agent` |
| Subgraphs as nodes | `app/agents/shared/rag_agent.py` |
| Node `error_handler` returning `Command(goto="synthesize")` | department agents → `failed` result; answer becomes `partial`, or `error` if all fail |
| `RetryPolicy` (transient errors only) and node `timeout` | retrieval and model nodes; the router enforces its own time budgets so the fallback policy still applies |
| Subgraph `checkpointer=False` | department agents' private state (retrieved text) is not persisted |
| `defer=True` | `synthesize` waits for all branches |
| `interrupt()` / `Command(resume=...)` | `clarify` |
| Checkpointer (bounded `InMemorySaver` / pooled `AsyncPostgresSaver`) with a serializer allowlist of app types | multi-turn memory, interrupts |
| Store (`InMemoryStore` / `AsyncPostgresStore`) | remembered department choice, suggested in clarifications |
| `RemainingSteps` managed value | step-limit guard in `authorize` |
| Streaming: `custom` (progress), `messages` (answer tokens), `updates`; `subgraphs=True`, `version="v2"` | `orchestration/service.py` |

Routing decisions are cached by `CachingRouter` (TTL + LRU, `EDI_ASSISTANT__ROUTING_CACHE_*`)
only when Jev actually answered, so fail-closed or fallback decisions during an outage are never
reused. LangGraph's node cache was not used for this because it would also cache degraded
decisions and skip the routing progress event.

## Security controls

- Routing is advisory. Access is enforced by the `authorize` node, again by `DepartmentRetriever`
  (department + document permissions, before embedding; each chunk's permission must also belong
  to its department), and again by the Azure AI Search OData pre-filter; out-of-filter results
  are dropped and logged.
- HR documents marked `hr:sensitive:read` are only searchable by holders of that permission.
- Denied requests never reach retrieval or a model (tested).
- Retrieved text is wrapped in `<document>` tags with closing tags neutralised; prompts state that
  documents are untrusted, and Prompt Shields removes passages with injected instructions before
  any model sees them ([guardrails.md](guardrails.md)). Outputs are structured (Pydantic); citations must reference documents
  that were provided, unknown markers are removed, and answers without valid citations are
  reported as `insufficient_evidence`.
- Conversation threads are `sha256(subject)[:32]:<conversation_id>`, so a user can never read or
  resume another user's conversation. Assistant turns are tagged with their departments; when a
  user loses access to a department, those answers are hidden from the conversation history and
  excluded from follow-up rewriting.
- Abuse and cost limits: per user and replica, `EDI_ASSISTANT__REQUESTS_PER_MINUTE` and
  `__MAX_CONCURRENT_REQUESTS` (429 with `Retry-After`); the in-memory checkpointer keeps at most
  `__MEMORY_MAX_CONVERSATIONS` conversations (least recently used are dropped). Limits are not
  shared across replicas yet. Token budgets per question and per user and day (429
  `budget_exceeded`) bound model cost, see [guardrails.md](guardrails.md).
- SSE errors are generic (`assistant_error` + request ID). Node spans record node and department
  only — no prompts, documents or reasoning; interrupts are not recorded as errors.
- LangSmith (`app/observability/langsmith.py`) is attached per run, not via global environment
  variables. Run metadata carries a pseudonymous `user_key`, the conversation and request IDs —
  never the subject or name. `EDI_LANGSMITH__CONTENT=metadata` hides inputs and outputs before
  upload; `full` uploads prompts, retrieved documents (including `hr:sensitive:read` documents),
  answers and model reasoning to LangSmith and is rejected at startup outside local/test.
- `token` events stream the department answer when exactly one department is authorized, or the
  synthesis for multi-department questions, before citation cleanup and the groundedness check
  (PII-masked); the `answer` event is authoritative (unknown markers removed, refs prefixed per
  department, masked, `grounded` flag).
- Hardening backlog: disable Azure AI Search key authentication and use *Search Index Data
  Contributor* for ingestion, private networking, a shared rate limiter, and checkpoint retention
  for PostgreSQL.

## API

All endpoints require one of `sales:read`, `hr:read`, `purchasing:read`; 503 when the assistant
is not configured. `conversation_id`: 8–64 characters `[A-Za-z0-9_-]`.

| Method | Path | Body |
|---|---|---|
| POST | `/api/v1/assistant/conversations/{id}/messages` | `{"question": "...", "dashboard_department": "HR"?}` |
| POST | `/api/v1/assistant/conversations/{id}/clarification` | `{"departments": ["HR"]}` or `{"question": "..."}`; 409 if nothing is pending |
| GET | `/api/v1/assistant/conversations/{id}` | — (messages, last answer, pending clarification) |
| GET | `/api/v1/assistant/usage` | — (the caller's tokens and cost today, UTC, and the limits; see [guardrails.md](guardrails.md)) |

Questions and clarifications get 429 `budget_exceeded` (with `Retry-After`) once the caller's
daily token or cost budget is used up, and 429 `http_429` from the rate limiter.

Responses are Server-Sent Events by default (`?stream=false` returns the final event as JSON):

| Event | Data |
|---|---|
| `progress` | `{"type": "routing" \| "authorized" \| "department_started" \| "query_expanded" \| "retrieval" \| "query_rewritten" \| "sql_context" \| "sql_attempt" \| "department_finished" \| "guardrail", ...}`; `authorized.sources` lists `documents` and/or `database`; `query_expanded` carries the number of queries and the `since_year` filter; `guardrail` carries `stage` (`input`, `clarification`, `documents`, `output`) and `action` (`blocked`, `redacted`, `removed`, `checked`, `masked`), never the text; SQL events carry counts and status codes, never SQL |
| `token` | `{"text": "...", "citation_prefix": "H"?}` — streamed answer text, PII-masked with a short hold-back; `citation_prefix` (single department) maps `[n]` to the final refs. Streamed only for a single document agent or the synthesis of several agents |
| `clarification` | `{"message", "options": [{"value", "label"}], "suggested": [...]}` |
| `answer` | `{"status", "answer", "citations": [{"ref", "chunk_id", "document_id", "title", "section", "department", "source_url", "synthetic", "snippet"}], "data": [{"ref", "department", "columns", "rows", "row_count", "truncated", "tables", "chart", "sql"}], "departments", "notes", "router_source", "grounded"}`; `data[].sql` is `null` without `sql:view`; `grounded` is `true`/`false` after the groundedness check, `null` when not checked |
| `error` | `{"code": "assistant_error", "message", "request_id"}` |

`status`: `answered`, `partial`, `insufficient_evidence`, `clarification`, `refused`, `error`.

```powershell
curl.exe -N -X POST http://localhost:8000/api/v1/assistant/conversations/demo-0001/messages `
  -H "Authorization: Bearer $token" -H "Content-Type: application/json" `
  -d '{"question": "How long is the probation period for new team members?"}'
```

## Ingestion

`python -m app.rag.ingestion.ingest_corpus <corpus>` (from `backend/`) reads
`<corpus>/metadata/*.json` (`document_id`, `title`, `department`, `required_permission`, `file`,
`source_url`, `licence`, `synthetic`, optional `version` and `year`), validates each file by extension and content (PDF, Office
without macros, HTML, images, Markdown/text), extracts Markdown, removes front matter, chunks by
headings (tables kept whole or split by rows with the header repeated, SEC `PART`/`ITEM` lines
treated as headings), embeds `title | section + content` and replaces the document's chunks in
the index (deterministic chunk IDs). `--dry-run` stops before embedding; `--local-only` checks
only Markdown/text; `--recreate-index` rebuilds the index. Metadata whose permission does not
belong to the department is rejected. Each chunk stores the document's `year` and `version` for
metadata filters; `python -m app.rag.ingestion.backfill_metadata <corpus>` writes them onto
chunks indexed before these fields existed (no extraction or embedding).

### Extraction (`RoutingExtractor`)

| File | Document Intelligence page-limited (`MAX_PAGES=2`, `MAX_REQUEST_BYTES=4194304`; dev) | DI without limits (S0) | DI not configured |
|---|---|---|---|
| Markdown / text | local | local | local |
| PDF ≤ 2 pages | DI | DI | Docling |
| PDF > 2 pages | pages 1–2 as a new small PDF → DI; pages 3+ → Docling; Markdown joined | DI | Docling |
| PDF whose first pages exceed 4 MB | Docling | Docling if > limit | Docling |
| Images | DI (≤ 4 MB) | DI | Docling |
| DOCX / PPTX / XLSX / HTML | Docling (a page limit would truncate them) | DI | Docling |

The extractor actually used is recorded per document (e.g.
`document-intelligence:prebuilt-layout[1-2]+docling[3-]`). Docling runs locally (optional install
`pip install -e ".[ingestion]"`: Docling, PyTorch CPU, ONNX Runtime for RapidOCR); models are
downloaded from Hugging Face on first use, remote services are disabled. A table or paragraph
that spans pages 2 and 3 is extracted in two parts by different engines, so it may be split into
two chunks.

## Configuration

| Setting | Purpose |
|---|---|
| `EDI_ROUTER_MODEL__*` | Jev endpoint, key, model, `MIN_CONFIDENCE`, `FALLBACK` (`fail_closed` / `specialist_llm`) |
| `EDI_RAG_MODEL__*`, `EDI_ANSWER_MODEL__*` | Mistral chat models for agents and synthesis |
| `EDI_EMBEDDING_MODEL__*` | `mistral` / `mistral-embed` / `DIMENSIONS=1024` |
| `EDI_SEARCH__ENDPOINT`, `__API_KEY`, `__INDEX_NAME`, `__TOP_K`, `__VECTOR_K`, `__SEMANTIC_CONFIGURATION` | Azure AI Search; no key = Entra ID (`DefaultAzureCredential`) |
| `EDI_DOCUMENT_INTELLIGENCE__ENDPOINT`, `__API_KEY`, `__MODEL_ID`, `__MAX_PAGES`, `__MAX_REQUEST_BYTES` | Ingestion only; page/size limits for the 2-page split |
| `EDI_INGESTION__DOCLING_OCR`, `__DOCLING_TIMEOUT_SECONDS` | Docling OCR for scanned pages; per-document time limit |
| `EDI_INGESTION__CHUNK_MAX_CHARS`, `__CHUNK_OVERLAP_CHARS`, `__MAX_FILE_BYTES`, `__EMBEDDING_BATCH_SIZE` | Chunking and batching |
| `EDI_ASSISTANT__CHECKPOINTER` (`memory` / `postgres`), `__DEPARTMENT_THRESHOLD`, `__MAX_RETRIEVAL_ATTEMPTS`, `__HISTORY_TURNS`, `__MAX_QUESTION_CHARS`, `__RECURSION_LIMIT` | Orchestrator behaviour; `postgres` requires `EDI_DATABASE__POSTGRES_DSN` |
| `EDI_ASSISTANT__ROUTING_CACHE_SECONDS`, `__ROUTING_CACHE_SIZE` | Cache of successful Jev decisions (0 = off) |
| `EDI_ASSISTANT__MULTI_QUERY`, `__FUSED_TOP_K` | Queries in the first search (question + variants, 1 = off) and passages kept after fusion |
| `EDI_CONTENT_SAFETY__*`, `EDI_GUARDRAILS__*`, `EDI_GUARD_MODEL__*`, `EDI_BUDGET__*` | Guardrails and budgets, see [guardrails.md](guardrails.md) |
| `EDI_LANGSMITH__ENABLED`, `__API_KEY`, `__PROJECT`, `__ENDPOINT`, `__CONTENT` (`metadata` / `full`) | LangSmith tracing; `full` only in local/test |
| `EDI_ASSISTANT__REQUESTS_PER_MINUTE`, `__MAX_CONCURRENT_REQUESTS`, `__MEMORY_MAX_CONVERSATIONS` | Per-user limits (429) and the in-memory conversation bound |
| `EDI_SEARCH__TIMEOUT_SECONDS`, `EDI_DOCUMENT_INTELLIGENCE__TIMEOUT_SECONDS` | Upper bound per search / per document analysis |
| `EDI_EVALUATION_MODEL__*` | Offline evaluation judge only (RAGAS, OpenAI-compatible `BASE_URL`); see [evaluation](../evaluation/README.md) |
