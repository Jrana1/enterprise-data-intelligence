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

## 2b. AdventureWorks on a local SQL Server (no Docker)

On a PC with a local SQL Server 2022 instance (e.g. Developer Edition) and `sqlcmd`, restore the
official sample with Windows authentication (requires sysadmin or dbcreator):

```powershell
powershell -ExecutionPolicy Bypass -File .\database\adventureworks\restore-local.ps1
# options: -Server "localhost\SQLEXPRESS"  -Database AdventureWorks2022  -Replace
```

The script downloads `AdventureWorks2022.bak` (git-ignored) from Microsoft's `sql-server-samples`
release, grants the SQL Server service account read access and restores it. It is a no-op if the
database already exists. This instance listens on port 1433, which conflicts with the `mssql`
compose service — stop one of them before using the other.

## 3. Backend without Docker

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --reload --port 8000
```

The backend reads `.env` from its working directory; copy or link the root `.env` into `backend/` when running outside Docker.

## 3b. Agentic RAG assistant

Needs Azure AI Search, Azure AI Document Intelligence (for PDF/Office files), a Mistral API key
and, for routing, a TypeSafe (Jev) key. See [agentic-rag.md](../architecture/agentic-rag.md).

1. Provision the Azure services, write their endpoints and keys into `backend/.env` and ingest the
   Markdown documents with one script (from the repository root, signed in with `az login` as
   subscription Owner):
   ```powershell
   .\scripts\setup-assistant.ps1
   ```
   It applies only the AI resources from `infra/terraform/ai.tf` and
   `infra/terraform/content_safety.tf` (Search, Document Intelligence, Content Safety F0 for
   Prompt Shields, the backend's *Search Index Data Reader* and *Cognitive Services User* roles;
   Terraform shows the plan and asks for confirmation; the container apps are not touched), reads
   `search_endpoint`, `search_admin_key`, `document_intelligence_endpoint`,
   `document_intelligence_key`, `content_safety_endpoint` and `content_safety_key` from the
   Terraform outputs into `backend/.env` without printing them, then runs ingestion with
   `--local-only` (dry run first). Options: `-SkipApply` (services exist), `-SkipIngest`,
   `-AllDocuments` (PDF/Office too, see step 4), `-Departments HR`, `-SearchLocation` /
   `-DocumentIntelligenceLocation` (if the region is not allowed), `-AutoApprove`.
2. In `backend/.env` set the Mistral key in `EDI_RAG_MODEL__API_KEY`, `EDI_ANSWER_MODEL__API_KEY`
   and `EDI_EMBEDDING_MODEL__API_KEY`, and `EDI_ROUTER_MODEL__API_KEY` for Jev (before step 1's
   ingestion, which needs the embedding key). Without a Jev key the router fails closed (every
   question asks for clarification) unless `EDI_ROUTER_MODEL__FALLBACK=specialist_llm`.
3. Optional persistent conversations: `docker compose up -d postgres`, then set
   `EDI_DATABASE__POSTGRES_DSN=postgresql+psycopg://edi:<password>@localhost:5432/edi` and
   `EDI_ASSISTANT__CHECKPOINTER=postgres` (tables are created on startup).
4. Later, ingest PDFs and Office files too: install the local extractor (Docling, once; a few GB
   including PyTorch and models) and re-run the script without the Terraform step:
   ```powershell
   cd backend; .\.venv\Scripts\python.exe -m pip install -e ".[dev,ingestion]"; cd ..
   .\scripts\setup-assistant.ps1 -SkipApply -AllDocuments
   ```
   The corpus itself comes from `knowledge_base\scripts\download_public_corpus.py` and
   `python -m app.rag.ingestion.convert_html_corpus` (see `knowledge_base/README.md`).
   With the free Document Intelligence tier keep `EDI_DOCUMENT_INTELLIGENCE__MAX_PAGES=2` and
   `__MAX_REQUEST_BYTES=4194304` (as in `.env.example`): pages 1–2 go to Document Intelligence,
   the rest to Docling. Docling on CPU takes roughly 10–30 s per page range for the first
   document (model loading) and less afterwards; long PDFs take minutes.
5. Guard model for the groundedness check: set `EDI_GUARD_MODEL__PROVIDER=mistral`,
   `EDI_GUARD_MODEL__MODEL` (e.g. `mistral-medium-latest`) and `EDI_GUARD_MODEL__API_KEY`.
   Without it the check is off. Budgets and PII policies have defaults
   (`EDI_BUDGET__*`, `EDI_GUARDRAILS__*` in `.env.example`); see
   [guardrails.md](../architecture/guardrails.md).
6. Indexes created before the `year`/`version` fields existed: add them in place and fill them
   from the corpus metadata (no extraction, no embeddings):
   ```powershell
   cd backend; .\.venv\Scripts\python.exe -m app.rag.ingestion.backfill_metadata ..\knowledge_base\public_corpus\downloads
   ```
7. Start the backend (section 3). The log line `Assistant ready` confirms the configuration
   (`prompt_shields`, `groundedness_check`, `text_to_sql`); `Assistant disabled: <reason>` names
   what is missing, and the endpoints answer 503.

## 3c. Text-to-SQL (data questions in the assistant)

Needs the assistant from 3b, AdventureWorks (2b or Azure SQL) and a SQL model. See
[text-to-sql.md](../architecture/text-to-sql.md).

1. In `backend/.env` set `EDI_SQL_MODEL__PROVIDER=mistral`, `EDI_SQL_MODEL__MODEL` and
   `EDI_SQL_MODEL__API_KEY`, and `EDI_DATABASE__MSSQL_DSN`.
2. Least privilege for generated SQL. Azure SQL: the DSN already uses `edi_reader`
   (`database/migrations/001_create_edi_reader.sql`). Local SQL Server with Windows authentication
   (you are `dbo`): create the impersonation user once and let the agents use it:
   ```powershell
   sqlcmd -S localhost -d AdventureWorks2022 -E -b -i database\migrations\002_local_edi_reader_without_login.sql
   ```
   and set `EDI_TEXT_TO_SQL__EXECUTE_AS_USER=edi_reader`. Without it the start-up check logs
   `Text-to-SQL disabled: the database user for generated SQL can write ...` and the assistant
   answers from documents only. Then (local and Azure SQL) deny the never-available columns:
   ```powershell
   sqlcmd -S localhost -d AdventureWorks2022 -E -b -i database\migrations\003_deny_never_columns.sql
   ```
3. Train the agent memory (index `edi-sql-memory`, admin key from 3b):
   ```powershell
   cd backend; .\.venv\Scripts\python.exe -m app.text_to_sql.memory_cli train
   ```
   Re-run it after editing `backend/app/text_to_sql/catalogs/*.yaml` (and
   `python -m app.text_to_sql.schema_snapshot` after adding catalog tables or changing the
   database schema). After an upgrade that changes the index schema, run `train --recreate`.
4. Restart the backend: `Assistant ready` now logs `text_to_sql: true`. Data questions show a
   result table and chart; users with the `platform_admin` role (permission `sql:view`) also see
   the SQL.

## 4. Frontend without Docker

```powershell
cd frontend
npm install
$env:VITE_API_BASE_URL="http://localhost:8000"
$env:VITE_OIDC_AUTHORITY="http://localhost:8080/realms/edi"
$env:VITE_OIDC_CLIENT_ID="edi-frontend"
npm run dev
```

## 4b. Sign in with Microsoft Entra ID locally

Prerequisites (portal): app registrations `edi-api` (scope `access`, app roles with the values in
`backend/app/security/permissions.py`, v2 access tokens) and `edi-frontend` (SPA redirect URI
`http://localhost:5173`, delegated permission `edi-api/access`), and your user assigned to roles on
the `edi-api` enterprise application.

- `backend/.env`: `EDI_AUTH__ISSUER_URL`, `EDI_AUTH__JWKS_URL`, `EDI_AUTH__AUDIENCE`,
  `EDI_AUTH__ROLES_CLAIM=roles` as in `.env.example`; leave `EDI_AUTH__DEV_USER_ROLES` unset.
- `frontend/.env.local`:
  ```dotenv
  VITE_API_BASE_URL=http://localhost:8000
  VITE_AUTH_MODE=oidc
  VITE_OIDC_AUTHORITY=https://login.microsoftonline.com/<tenant-id>/v2.0
  VITE_OIDC_CLIENT_ID=<edi-frontend client ID>
  VITE_OIDC_SCOPE=openid profile offline_access api://<edi-api client ID>/access
  ```
  `VITE_OIDC_SCOPE` must contain the API scope; otherwise Entra issues a token for Microsoft Graph
  and the API answers 401. The page must be served from exactly `http://localhost:5173` (the
  registered redirect URI). Restart `npm run dev` after changing `.env.local`.

## 5. Sales Dashboard on one machine without Docker or Keycloak

For a PC with a local SQL Server (see 2b) but no identity provider:

1. `backend/.env`: set `EDI_ENVIRONMENT=local`, `EDI_DATABASE__MSSQL_DSN=...` (local Windows-auth
   example in `.env.example`) and `EDI_AUTH__DEV_USER_ROLES=["sales_analyst"]`. Use
   `["executive"]` for all departments plus the cross-department comparison, and add
   `"hr_manager"` to see the confidential HR pay and gender aggregates.
2. `frontend/.env.local` (git-ignored by `*.local`):
   ```dotenv
   VITE_API_BASE_URL=http://localhost:8000
   VITE_AUTH_MODE=dev
   ```
3. Start the backend bound to loopback and the Vite dev server, then open http://localhost:5173
   (Overview, Sales, Human Resources and Purchasing dashboards):
   ```powershell
   cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
   cd frontend; npm run dev
   ```

Safeguards: the backend refuses to start with dev roles unless `EDI_ENVIRONMENT=local` and no
hosting platform is detected, and only applies them to token-less requests from `127.0.0.1`/`::1`
with a loopback `Host` header and no proxy headers (so not via Docker port mapping, DNS rebinding
or a forwarding proxy). Other processes and users on the same machine can still use it. The
frontend honours `VITE_AUTH_MODE=dev` only on the Vite dev server, never in a production build. A
yellow banner is shown while this mode is active. The dashboard reads with your Windows login in
this setup — use a read-only SQL login anywhere else.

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
