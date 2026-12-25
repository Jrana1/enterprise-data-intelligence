# Implementation roadmap

Each phase: plan → implement → tests → run tests → code review → security review → fix → docs → summary. Security foundations are part of every phase.

| Phase | Scope | Status |
|---|---|---|
| 1 | Architecture, Copilot instructions/skills/agents, quality tools, repo structure, Docker, auth + RBAC foundation, observability foundation | ✅ Done (Docker stack not yet started locally — see [setup.md](setup.md)) |
| 2 | SQL Server + AdventureWorks restore, read-only logins/views, KPI definitions, dashboard APIs, Sales Dashboard | 🚧 In progress — done: local restore script, central read-only executor, Sales KPI API (`/api/v1/dashboards/sales/*`) and Sales Dashboard page, Azure SQL with a read-only contained user, ODBC Driver 18 in the backend image. Open: per-department logins/curated views, `database/metadata` |
| 3 | Sales SQL Agent: schema metadata + glossary, SQLGlot validator, central executor, answer generation, Assistant page, Query History | 🚧 In progress — done: department catalogs, SQLGlot validator, SQL agent memory (Azure AI Search), Text-to-SQL agents for all departments with result tables and charts in the Assistant page ([text-to-sql.md](../architecture/text-to-sql.md), [ADR 0007](../architecture/adr/0007-text-to-sql-following-vanna.md)). Open: Query History page |
| 4 | Jev router adapter (department + capability), authz gate, HR & Purchasing SQL agents, LangGraph orchestration | ✅ Done — Jev adapter with explicit fallback, authz gate, LangGraph orchestrator ([agentic-rag.md](../architecture/agentic-rag.md)), SQL agents dispatched by capability |
| 5 | Document index, ingestion pipeline, embeddings, retrieval, Sales RAG Agent with citations, Knowledge Management page | 🚧 In progress — done: Azure AI Search + Document Intelligence ([ADR 0005](../architecture/adr/0005-azure-ai-search-and-document-intelligence.md)), ingestion CLI, ACL-filtered retrieval, RAG agents with citations, assistant API (SSE). Assistant page (streaming, citations, clarification). Open: Knowledge Management page and upload endpoint |
| 6 | HR & Purchasing RAG agents, document authorization, hybrid SQL + RAG workflow | ✅ Done — HR & Purchasing RAG agents, document authorization (incl. `hr:sensitive:read` documents), HYBRID questions run document and SQL agents in parallel |
| 7 | HR, Purchasing, Overview dashboards; filters, drill-downs; dashboard context → assistant | 🚧 In progress — done: HR (with sensitive pay/gender for `hr:sensitive:read`, small-group suppression), Purchasing and Overview (permission-scoped sections, cross-department comparison) APIs and pages with URL filters and drill-downs. Open: dashboard context → assistant (needs Phase 3) |
| 8 | Security hardening, security test suite, formal security review | 🚧 In progress — done: input guardrails (PII policy, Prompt Shields on questions and retrieved passages), output guardrails (groundedness check, PII masking), token and cost budgets ([guardrails](../architecture/guardrails.md), [ADR 0008](../architecture/adr/0008-guardrails-prompt-shields-pii-groundedness-budgets.md)). Open: shared rate limits/budgets across replicas, audit log, WAF/API gateway |
| 9 | Routing/SQL/RAG evaluation runners, dashboard tests, tracing visualization, Agent Monitoring, latency optimization | 🚧 In progress — done: routing, retrieval, generation, security and SQL runners (LangSmith + RAGAS, [evaluation](../evaluation/README.md)). Open: dashboard tests, monitoring, latency |
| 10 | Docker finalization, CI/CD, startup validation, docs, Azure architecture | ⏳ |

## Dependencies to add when the phase needs them

- Phase 2: `sqlalchemy`, `pyodbc` (✅ added; driver loaded lazily, so images without ODBC Driver 18 still start), ODBC Driver 18 in the backend image, `alembic`
- Phase 3: `sqlglot`, `langchain-core` (added), `langchain-mistralai` (added), `langgraph` (added)
- Phase 4: direct `httpx` client for Jev (added), `langgraph-checkpoint-postgres` (added)
- Phase 5: `psycopg[binary,pool]`, `azure-search-documents`, `azure-ai-documentintelligence`,
  `azure-identity`, `beautifulsoup4` + `lxml` (all added; pgvector, `pypdf` and `python-docx` are
  not needed with Azure AI Search and Document Intelligence)

## Quality gates (enforced in CI)

Backend: ruff check + format, mypy `--strict` (app), pytest with coverage. Frontend: oxlint, Prettier, `tsc -b`, Vitest, build, Playwright smoke. Compose config validation and image builds. Security workflow: pip-audit, npm audit, gitleaks, CodeQL.
