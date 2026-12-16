# Deployment

## Local (current)

Docker Compose — see [../development/setup.md](../development/setup.md). Images: `backend/Dockerfile` (python:3.12-slim, non-root UID 10001, healthcheck) and `frontend/Dockerfile` (multi-stage, unprivileged nginx).

## Continuous integration

- GitHub: `.github/workflows/ci.yml` (backend, frontend, compose) and `.github/workflows/security.yml`.
- Azure DevOps: `azure-pipelines.yml` runs the backend (ruff, mypy, pytest) and frontend (lint, format, typecheck, Vitest, build, Playwright smoke) jobs on pushes to `main` and on pull requests. It has no compose or security jobs yet.

## Azure target architecture (Phase 10, draft)

| Concern | Azure service |
|---|---|
| Frontend | Azure Static Web Apps or Container Apps (nginx image) |
| Backend | Azure Container Apps (managed identity, min replicas ≥ 1) |
| Relational data | Azure SQL Database (AdventureWorks), per-department contained users |
| Vector store | Azure Database for PostgreSQL Flexible Server with `vector` extension |
| Identity | Microsoft Entra ID (app roles = application roles; `EDI_AUTH__ROLES_CLAIM=roles`) |
| Secrets | Azure Key Vault, referenced by Container Apps secrets |
| Observability | Azure Monitor / Application Insights via OTLP |
| Images | Azure Container Registry |
| CI/CD | GitHub Actions with OIDC federated credentials (no stored cloud secrets) |

Network: private endpoints for SQL, PostgreSQL and Key Vault; backend ingress restricted to the frontend origin; outbound allowlist for TypeSafe and Mistral endpoints.
