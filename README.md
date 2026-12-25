# Enterprise Multi-Agent Data Intelligence Platform

Ask natural-language questions about enterprise data (SQL Server / AdventureWorks) and departmental knowledge (RAG over PostgreSQL + pgvector), explore BI dashboards, and see which agents produced each answer — with security enforced in code, not by the LLM.

- **Routing**: Jev (TypeSafe AI System One model) — typed department/capability decisions with calibrated confidence
- **Specialists**: Mistral via LangChain — SQL, RAG, analytics and answer synthesis per department (Sales, HR, Purchasing)
- **Orchestration**: LangGraph · **API**: FastAPI · **UI**: React + TypeScript + Tailwind + Recharts · **Auth**: OIDC (Keycloak locally)

> **Status: Phase 1 complete** — foundation, security baseline, Copilot customizations and tooling. Business features arrive in Phases 2–10 ([roadmap](docs/development/roadmap.md)). Pages currently show "Planned for Phase N" and no data.

## Quick start

```powershell
Copy-Item .env.example .env   # fill in passwords
docker compose up -d --build  # frontend http://localhost:5173
```

Without Docker and test commands: [docs/development/setup.md](docs/development/setup.md).

## Documentation

- [Architecture overview](docs/architecture/overview.md)
- [Security & data-access boundaries](docs/architecture/security.md)
- [Model integration (Jev, Mistral, embeddings)](docs/architecture/model-integration.md)
- [Agentic RAG](docs/architecture/agentic-rag.md) · [Text-to-SQL agents](docs/architecture/text-to-sql.md) · [Guardrails](docs/architecture/guardrails.md)
- [ADRs](docs/architecture/adr/)
- [Roadmap](docs/development/roadmap.md) · [Evaluation](docs/evaluation/README.md) · [Deployment](docs/deployment/README.md)

## Repository layout

```
.github/      Copilot instructions, agents, skills, CI/security workflows
backend/      FastAPI + LangGraph (app/, tests/)
frontend/     React + TypeScript (src/, tests/)
database/     AdventureWorks restore, metadata, migrations
knowledge_base/ Synthetic demo documents (clearly labelled) and metadata
evaluation/   Routing / SQL / RAG / security datasets
infra/        Keycloak realm (local OIDC)
docs/         Architecture, development, deployment, evaluation
```
