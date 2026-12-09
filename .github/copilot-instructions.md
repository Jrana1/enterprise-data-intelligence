# Copilot instructions — Enterprise Data Intelligence Platform

Multi-agent Text-to-SQL + RAG + BI dashboards over AdventureWorks (SQL Server) and departmental
documents (PostgreSQL + pgvector). Backend: Python 3.12, FastAPI, LangGraph, LangChain, SQLAlchemy,
SQLGlot. Frontend: React + TypeScript, Tailwind, Recharts. Auth: OIDC (Keycloak locally).

Read first: `docs/architecture/overview.md`, `docs/architecture/security.md`,
`docs/architecture/model-integration.md`, `docs/development/roadmap.md`.

## Non-negotiable rules

1. **The LLM never enforces security.** Authorization lives in deterministic code
   (`backend/app/security/`) and is re-checked at every boundary: API, router dispatch, SQL
   execution, retrieval, dashboards. Deny by default.
2. **SQL is read-only and centrally executed.** Agents produce SQL *proposals*; only the
   execution service runs them, after SQLGlot validation (SELECT-only, T-SQL dialect,
   schema/table/column allowlist per department, row limit, timeout) using a least-privilege login.
3. **Unauthorized documents never reach a prompt.** Retrieval filters by department/ACL in the
   database query itself, not after the fact.
4. **No hard-coded models, endpoints or secrets.** Everything comes from `app.config.Settings`
   (env prefix `EDI_`, nested `__`). Update `.env.example` when adding settings.
5. **Router ≠ specialist.** Routing uses Jev (TypeSafe System One API: typed Choice/Noul answers
   with confidence, no text). Specialists use Mistral via LangChain. Embeddings are configured
   separately. Never silently substitute a model; fallbacks must be explicit and traced.
6. **No fabrication.** Never invent data, test results, review findings, citations or document
   content. Demo documents live in `knowledge_base/demo_documents/` and are labelled synthetic.
7. **No chain-of-thought exposure.** Monitoring shows routing decisions, agents, timings,
   validation outcomes and trace IDs — never hidden prompts, credentials or private reasoning.
8. **Answers separate** document facts (cited), database values (with SQL), and interpretation.
   Never present a causal explanation that is not supported by evidence.

## Conventions

- Python: typed (`mypy --strict` on `app`), Pydantic v2 models at boundaries, `async` I/O,
  absolute imports only, ruff formatting (line length 100). Errors use the envelope
  `{"error": {"code", "message", "request_id"}}`; never leak internals.
- LangGraph: typed state (`TypedDict`/Pydantic), deterministic edges where the flow is known,
  one node = one responsibility, parallel branches via `Send` only when independent.
- Frontend: function components, strict TS, React Query for server state, Tailwind for styling,
  Recharts for charts fed only by API data. Navigation hiding is UX only — the API enforces access.
- Tests: pytest (`backend/tests/unit`, `backend/tests/api`), Vitest (`frontend/tests/unit`),
  Playwright (`frontend/tests/e2e`). Security behaviour (401/403, filtering) must have tests.
- Evaluation datasets in `evaluation/` are JSONL with expected outcomes; do not edit expectations
  to make a run pass.

## Commands

```powershell
# backend (from backend/)
.\.venv\Scripts\ruff.exe check . ; .\.venv\Scripts\mypy.exe app tests ; .\.venv\Scripts\pytest.exe
# frontend (from frontend/)
npm run lint ; npm run typecheck ; npm test ; npm run build ; npm run test:e2e
```

## Workflow per phase

Plan → implement → tests → run tests → code review → security review → fix → docs → summary.
Only claim a review or test happened if it was actually executed; report real output.
