# Security architecture and data-access boundaries

**Principle: the LLM is never responsible for enforcing security.** All decisions below are made by deterministic code and enforced again at the layer that touches data.

## Trust boundaries

| Boundary | Enforcement (implemented ✅ / planned ⏳) |
|---|---|
| Browser → API | ✅ OIDC bearer JWT: RS*/ES*/PS* only (HS*/`none` rejected at config), issuer, audience, `exp`/`iat`/`sub` required, JWKS from IdP. Local-only dev sign-in (`EDI_AUTH__DEV_USER_ROLES`): startup rejects it unless `EDI_ENVIRONMENT=local` and when a hosting platform is detected (`CONTAINER_APP_NAME`, `WEBSITE_SITE_NAME`, `KUBERNETES_SERVICE_HOST`); applied only to token-less requests with a loopback peer, a loopback `Host` header (DNS rebinding) and no proxy headers; tested. Residual risk: other processes/users on the same machine can use it |
| API → handlers | ✅ `require_permissions(...)` dependencies, deny by default, generic error envelope, request IDs, security headers |
| Router → specialists | ⏳ Authz gate after routing: `Principal.can_access_departments()` (✅ implemented + tested) |
| Agents → SQL Server | ⏳ Central executor; SQLGlot SELECT-only + allowlists; per-department read-only logins; timeout; row cap |
| Dashboards → SQL Server | ✅ Static parameterized queries in `app/dashboards/` run only via `app/database/executor.py`: timeout, row cap, rollback, generic errors, and a first-line statement guard (single comment-free SELECT/WITH, no write/exec/`INTO`/`OPENROWSET`/`xp_`/`sp_` keywords). The guard is not a SQL validator — model-generated SQL must also pass SQLGlot validation (Phase 3). ✅ Azure: contained read-only user `edi_reader` (SELECT on Sales/Production/Purchasing/HumanResources, DENY on credit-card and job-candidate tables, `db_denydatawriter`), encrypted connection; ⏳ per-department logins and curated views |
| Agents → documents | ⏳ ACL filter inside the pgvector query; retrieved text treated as untrusted |
| Dashboards | ✅ Per-department endpoints `/api/v1/dashboards/{sales,hr,purchasing}/*` require the department's read permission (re-checked in each service), server-side filtering with validated parameters. HR pay and gender queries run only with `hr:sensitive:read`; pay averages for departments smaller than 5 employees are suppressed, and the gender split is company-wide only (never per department) and suppressed when any category, including an empty one, is below 5. `/api/v1/dashboards/overview` returns only permitted departments; the combined revenue-vs-spend view requires `Principal.can_access_departments` (both departments + `analytics:cross_department`) |
| Monitoring | ✅ `/platform/models` exposes provider/model only (never URLs/keys); ⏳ traces without prompts/CoT |

## Roles and permissions (source: `backend/app/security/permissions.py`)

| Role | sales:read | hr:read | hr:sensitive:read | purchasing:read | analytics:cross_department | knowledge:manage | monitoring:read |
|---|---|---|---|---|---|---|---|
| sales_analyst | ✅ | | | | | | |
| hr_analyst | | ✅ | | | | | |
| hr_manager | | ✅ | ✅ | | | | |
| purchasing_analyst | | | | ✅ | | | |
| executive | ✅ | ✅ | | ✅ | ✅ | | |
| knowledge_admin | | | | | | ✅ | |
| platform_admin | | | | | | | ✅ |

Notes:
- Unknown roles grant nothing. Admin roles do **not** imply data access.
- Holding two department roles does not permit combining them; cross-department aggregation requires `analytics:cross_department`.

## SQL data-access matrix (AdventureWorks, Phase 2-4)

| Department | Allowed schemas / objects | Restricted (requires extra permission or never) |
|---|---|---|
| Sales | `Sales.*` (orders, details, territory, customer, store, special offer), `Production.Product`, `Production.ProductSubcategory`, `Production.ProductCategory` | `Sales.CreditCard`, `Sales.PersonCreditCard` (never); `Person.EmailAddress`, `Person.PersonPhone`, `Person.Address` (never); `Person.Person` names only via a curated view |
| HR | `HumanResources.Department`, `HumanResources.Employee` (non-sensitive columns), `HumanResources.EmployeeDepartmentHistory`, `HumanResources.Shift` | `HumanResources.EmployeePayHistory`, `Employee.NationalIDNumber`, `BirthDate`, `MaritalStatus`, `Gender`, `LoginID` → `hr:sensitive:read` only; `HumanResources.JobCandidate` (never) |
| Purchasing | `Purchasing.*` (vendors, purchase orders, product vendor, ship method), `Production.Product*` | Vendor contact PII in `Person.*` (never) |

Enforced in three layers: (1) SQL Server per-department login with `db_denydatawriter` and SELECT granted only on curated views/tables; (2) SQLGlot allowlist validation of tables/columns; (3) executor timeout/row cap. Scenario 6 ("Show employee salary information" by a Sales user) is denied at the routing authz gate before any SQL generation; `EmployeePayHistory` would be rejected again by the validator and the database login.

## RAG document access (Phase 5-6)

- Every chunk stores `department`, `allowed_permissions`, `synthetic`.
- Retrieval query includes `WHERE department = ANY(:authorized)`; unauthorized chunks are never loaded into memory, let alone into prompts.
- Uploads: `knowledge:manage` only; extension + magic-byte validation, size limit, no archives/macros, server-generated storage names.
- Prompt-injection mitigation: retrieved text delimited and labelled untrusted; models have no tools that change state; output validated against structured schemas; citations must reference retrieved chunk IDs.

## Secrets

Environment variables locally (`.env`, git-ignored; `.env.example` has no values). Azure: Key Vault + managed identity. `SecretStr` for keys/DSNs. gitleaks in pre-commit and CI.

## Audit and observability

JSON logs with request ID; authorization denials logged with subject and missing permissions (no tokens). Phase 9 adds an audit log of route, tables/documents accessed and outcome.
