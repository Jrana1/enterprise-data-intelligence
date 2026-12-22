# Architecture overview

Status: Phase 1 (foundation). Components marked *(Phase N)* are designed but not implemented yet.

## Context

```mermaid
flowchart LR
  user([Business user]) -->|OIDC login| idp[Keycloak / Entra ID]
  user --> web[React SPA]
  web -->|Bearer JWT| api[FastAPI backend]
  api -->|JWKS| idp
  api --> orch[LangGraph orchestrator]
  orch -->|typed decisions| jev[[Jev - TypeSafe System One API]]
  orch -->|generation| mistral[[Mistral - specialist models]]
  orch --> sqlx[SQL execution service]
  orch --> rag[RAG retrieval service]
  sqlx -->|read-only login| mssql[(SQL Server - AdventureWorks)]
  rag -->|hybrid search + ACL pre-filter| search[(Azure AI Search)]
  rag -->|embeddings| emb[[Mistral embeddings]]
  orch -->|checkpoints, store| pg[(PostgreSQL)]
  ingest[Ingestion CLI] -->|layout extraction| di[[Azure Document Intelligence]]
  ingest --> search
  api --> dash[Dashboard KPI service]
  dash --> mssql
  api -. OTLP .-> otel[(Jaeger / OTel collector)]
```

## Backend layers

| Layer | Package | Responsibility |
|---|---|---|
| API | `app/api` | HTTP, auth dependencies, request IDs, security headers, error envelope |
| Security | `app/security` | OIDC token verification, `Principal`, policy-as-code RBAC |
| Orchestration | `app/orchestration` | LangGraph graph, typed state, authz gate, assistant service ([agentic-rag.md](agentic-rag.md)) |
| Agents | `app/agents/{routing,sales,hr,purchasing,shared}` | Router (Jev) ✅, per-department RAG agents ✅; SQL / Analytics agents *(Phase 3)* |
| Text-to-SQL *(Phase 3)* | `app/text_to_sql` | Schema metadata, SQLGlot validation, central read-only executor |
| RAG | `app/rag/{ingestion,retrieval,embeddings,vector_store}` | Document Intelligence extraction, chunking, Azure AI Search with ACL pre-filter |
| Dashboards *(Phase 2, 7)* | `app/dashboards`, `app/analytics` | KPI definitions and queries |
| Models *(Phase 3-4)* | `app/models` | Provider-independent model factories per role |
| Data access *(Phase 2)* | `app/database` | Engines, per-department least-privilege connections |
| Observability | `app/observability` | JSON logs with request ID, OpenTelemetry |

Dependency direction is strictly downward: `api → orchestration → agents → text_to_sql/rag/dashboards → database/vector_store`. Department packages never import each other.

## Request workflow (Phase 3+)

```mermaid
flowchart TD
  A[Request intake] --> B[AuthN: verify JWT -> Principal]
  B --> C[Department router - Jev Noul per department]
  C --> D[Capability router - Jev Choice]
  D --> E{Authz gate - code}
  E -- denied --> R[Refusal; nothing sent to LLM]
  E -- clarify --> Q[Clarification question]
  E -- allowed --> F[Dispatch specialists - parallel Send]
  F --> G1[SQL agent: schema retrieval -> generate -> SQLGlot validate -> execute]
  F --> G2[RAG agent: ACL retrieval -> grounded answer + citations]
  F --> G3[Analytics agent: KPI data -> chart spec]
  G1 & G2 & G3 --> H[Aggregate results]
  H --> I[Answer synthesis - documents / data / interpretation separated]
  I --> J[Evidence verification]
  J --> K[Format response + trace metadata]
```

Routing decisions are typed (`app/agents/routing/contracts.py`) and validated; the authz gate (`Principal.can_access_departments`) is deterministic code.

## Frontend

React 19 + TypeScript (strict), Vite, Tailwind v4, React Router, React Query, Recharts, `react-oidc-context` (Authorization Code + PKCE). Eight pages (`src/pages/*`), navigation filtered by `/api/v1/me` permissions. Page guards are UX; the API is the enforcement point.

## Local runtime

`docker-compose.yml`: SQL Server 2022 (Developer), PostgreSQL 17 + pgvector, Keycloak 26 (realm import with demo roles/users), Jaeger, backend, frontend (nginx). All ports bound to `127.0.0.1`.

## Key decisions

- [ADR 0001](adr/0001-modular-monorepo.md) – Modular monorepo and layering
- [ADR 0002](adr/0002-jev-router-with-explicit-fallback.md) – Jev as routing model, explicit fallback
- [ADR 0003](adr/0003-authorization-in-code-not-llm.md) – Authorization enforced in code at every boundary
- [ADR 0004](adr/0004-keycloak-for-local-oidc.md) – Keycloak for local OIDC, Entra ID for Azure
- [ADR 0005](adr/0005-azure-ai-search-and-document-intelligence.md) – Azure AI Search and Document Intelligence for document RAG
- [ADR 0006](adr/0006-langgraph-agentic-rag-orchestration.md) – LangGraph orchestrator with department RAG subgraphs

See also [security.md](security.md), [model-integration.md](model-integration.md) and [agentic-rag.md](agentic-rag.md).
