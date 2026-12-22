# Implementation roadmap

Each phase: plan → implement → tests → run tests → code review → security review → fix → docs → summary. Security foundations are part of every phase.

| Phase | Scope | Status |
|---|---|---|
| 1 | Architecture, Copilot instructions/skills/agents, quality tools, repo structure, Docker, auth + RBAC foundation, observability foundation | ✅ Done (Docker stack not yet started locally — see [setup.md](setup.md)) |
| 2 | SQL Server + AdventureWorks restore, read-only logins/views, KPI definitions, dashboard APIs, Sales Dashboard | 🚧 In progress — done: local restore script, central read-only executor, Sales KPI API (`/api/v1/dashboards/sales/*`) and Sales Dashboard page, Azure SQL with a read-only contained user, ODBC Driver 18 in the backend image. Open: per-department logins/curated views, `database/metadata` |
| 3 | Sales SQL Agent: schema metadata + glossary, SQLGlot validator, central executor, answer generation, Assistant page, Query History | ⏳ |
| 4 | Jev router adapter (department + capability), authz gate, HR & Purchasing SQL agents, LangGraph orchestration | ⏳ |
| 5 | pgvector schema, ingestion pipeline, embeddings, retrieval, Sales RAG Agent with citations, Knowledge Management page | ⏳ |
| 6 | HR & Purchasing RAG agents, document authorization, hybrid SQL + RAG workflow | ⏳ |
| 7 | HR, Purchasing, Overview dashboards; filters, drill-downs; dashboard context → assistant | 🚧 In progress — done: HR (with sensitive pay/gender for `hr:sensitive:read`, small-group suppression), Purchasing and Overview (permission-scoped sections, cross-department comparison) APIs and pages with URL filters and drill-downs. Open: dashboard context → assistant (needs Phase 3) |
| 8 | Security hardening, security test suite, formal security review | ⏳ |
| 9 | Routing/SQL/RAG evaluation runners, dashboard tests, tracing visualization, Agent Monitoring, latency optimization | ⏳ |
| 10 | Docker finalization, CI/CD, startup validation, docs, Azure architecture | ⏳ |

## Dependencies to add when the phase needs them

- Phase 2: `sqlalchemy`, `pyodbc` (✅ added; driver loaded lazily, so images without ODBC Driver 18 still start), ODBC Driver 18 in the backend image, `alembic`
- Phase 3: `sqlglot`, `langchain-core`, `langchain-mistralai`, `langgraph`
- Phase 4: `typesafe-sdk` or direct `httpx` client (already installed)
- Phase 5: `psycopg[binary]`, `pgvector`, `pypdf`, `python-docx`, `python-magic`/`filetype`,
  `beautifulsoup4` + `lxml` (HTML extraction; added)

## Quality gates (enforced in CI)

Backend: ruff check + format, mypy `--strict` (app), pytest with coverage. Frontend: oxlint, Prettier, `tsc -b`, Vitest, build, Playwright smoke. Compose config validation and image builds. Security workflow: pip-audit, npm audit, gitleaks, CodeQL.
