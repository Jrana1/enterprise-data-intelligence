# Development setup

## Prerequisites

- Python 3.12+ (`py -3.12` on Windows)
- Node.js 22+
- Docker Desktop (for the full stack: SQL Server, PostgreSQL/pgvector, Keycloak, Jaeger)

## 1. Configure

```powershell
Copy-Item .env.example .env
# Fill in MSSQL_SA_PASSWORD (SQL Server complexity rules), POSTGRES_PASSWORD,
# KEYCLOAK_ADMIN_PASSWORD, EDI_DEMO_USER_PASSWORD, and model keys when needed.
```

## 2. Full stack (Docker)

```powershell
docker compose up -d --build
```

| Service | URL |
|---|---|
| Frontend | http://localhost:5173 |
| Backend API docs (local only) | http://localhost:8000/docs |
| Keycloak | http://localhost:8080 (realm `edi`) |
| Jaeger UI | http://localhost:16686 |

Demo users (password = `EDI_DEMO_USER_PASSWORD`): `alice.sales`, `henry.hr`, `paula.purchasing`, `erin.exec`.

## 3. Backend without Docker

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --reload --port 8000
```

The backend reads `.env` from its working directory; copy or link the root `.env` into `backend/` when running outside Docker.

## 4. Frontend without Docker

```powershell
cd frontend
npm install
$env:VITE_API_BASE_URL="http://localhost:8000"
$env:VITE_OIDC_AUTHORITY="http://localhost:8080/realms/edi"
$env:VITE_OIDC_CLIENT_ID="edi-frontend"
npm run dev
```

## Quality gates

```powershell
# backend/
.\.venv\Scripts\ruff.exe check . ; .\.venv\Scripts\ruff.exe format --check . ; .\.venv\Scripts\mypy.exe app tests ; .\.venv\Scripts\pytest.exe --cov
# frontend/
npm run lint ; npm run format:check ; npm run typecheck ; npm test ; npm run build ; npm run test:e2e
```

Optional: `pip install pre-commit; pre-commit install` (ruff, gitleaks, hygiene hooks).

## GitHub Copilot customizations

- Repository instructions: `.github/copilot-instructions.md`
- Custom agents: `.github/agents/*.agent.md` — software-architect, code-reviewer, security-reviewer, test-engineer, documentation, rag-engineer, frontend-dashboard-reviewer
- Skills: `.github/skills/*/SKILL.md` — python-fastapi, langgraph-orchestration, secure-text-to-sql, rag-engineering, react-dashboard, security-engineering, testing-evaluation, documentation
