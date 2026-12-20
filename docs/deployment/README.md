# Deployment

## Local (current)

Docker Compose — see [../development/setup.md](../development/setup.md). Images: `backend/Dockerfile` (python:3.12-slim, non-root UID 10001, healthcheck) and `frontend/Dockerfile` (multi-stage, unprivileged nginx).

## Continuous integration

- GitHub: `.github/workflows/ci.yml` (backend, frontend, compose) and `.github/workflows/security.yml`.
- Azure DevOps: `azure-pipelines.yml` runs the backend (ruff, mypy, pytest) and frontend (lint, format, typecheck, Vitest, build, Playwright smoke) jobs on pushes to `main` and on pull requests. It has no compose or security jobs yet. On `main` (not PRs) a `Deploy` stage then builds and pushes both images to ACR, runs `terraform apply` with the new image tags and smoke-tests `/health/live` (see below).
- `pipelines/azure-connection-test.yml` (manual) checks that the `azure-edi` service connection can reach the subscription and the Terraform state.

## Azure dev environment (current)

Terraform lives in `infra/terraform/` (azurerm provider, state in an Azure Storage blob container
configured through a git-ignored `backend.hcl`). It creates, in `rg-edi-dev`:

- Log Analytics workspace (30-day retention, 0.5 GB/day cap)
- Azure Container Registry (Basic, admin user disabled)
- User-assigned managed identity with `AcrPull` on the registry, used by both apps to pull images
- Container Apps environment with `ca-edi-dev-backend` (port 8000, liveness `/health/live`) and
  `ca-edi-dev-frontend` (nginx, port 8080); both scale 0–2 replicas

Both app URLs are derived from the environment's default domain, so the pipeline can bake the
backend URL into the frontend image (`VITE_*` are build-time values) before the apps are updated.
Login uses Microsoft Entra ID: the backend runs with `EDI_ENVIRONMENT=staging` (identity provider
required, `/docs` disabled, dev sign-in impossible) and validates v2.0 access tokens from the
tenant (`entra_tenant_id`, audience `entra_api_client_id` in `env/dev.tfvars`, roles from the
`roles` claim). The frontend is built with the Entra authority, the `edi-frontend` client ID and
the scope `api://<edi-api>/access` (pipeline variables `oidc*`; identifiers, not secrets). App
registrations, app roles and role assignments are managed in the Entra portal.
The dashboard APIs (Overview, Sales, HR, Purchasing) return 503 in Azure until a database is
configured.
Not yet deployed: databases, Key Vault, Application Insights.

**One-time bootstrap** (from a PC with `az login` as a subscription Owner). Creating the `AcrPull`
role assignment needs role-assignment rights that the pipeline identity does not have, and the
registry must exist before the pipeline can push images:

```bash
cd infra/terraform
terraform init -backend-config=backend.hcl
terraform apply -var-file=env/dev.tfvars \
  -var backend_image=unused -var frontend_image=unused \
  -target=azurerm_role_assignment.apps_acr_pull \
  -target=azurerm_container_app_environment.main
```

After that, deploy by pushing to `main`. `backend_image`/`frontend_image` are required on purpose:
a local `terraform apply` must pass the image tags currently deployed (see the latest pipeline run),
otherwise it would replace the running images.

## Azure target architecture (Phase 10, draft)

The services below are added incrementally.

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
| CI/CD | Azure Pipelines with workload identity federation (no stored cloud secrets) |

Network: private endpoints for SQL, PostgreSQL and Key Vault; backend ingress restricted to the frontend origin; outbound allowlist for TypeSafe and Mistral endpoints.
