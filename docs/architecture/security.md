# Security architecture and data-access boundaries

**Principle: the LLM is never responsible for enforcing security.** All decisions below are made by deterministic code and enforced again at the layer that touches data.

## Trust boundaries

| Boundary | Enforcement (implemented ✅ / planned ⏳) |
|---|---|
| Browser → API | ✅ OIDC bearer JWT: RS*/ES*/PS* only (HS*/`none` rejected at config), issuer, audience, `exp`/`iat`/`sub` required, JWKS from IdP. Local-only dev sign-in (`EDI_AUTH__DEV_USER_ROLES`): startup rejects it unless `EDI_ENVIRONMENT=local` and when a hosting platform is detected (`CONTAINER_APP_NAME`, `WEBSITE_SITE_NAME`, `KUBERNETES_SERVICE_HOST`); applied only to token-less requests with a loopback peer, a loopback `Host` header (DNS rebinding) and no proxy headers; tested. Residual risk: other processes/users on the same machine can use it |
| API → handlers | ✅ `require_permissions(...)` dependencies, deny by default, generic error envelope, request IDs, security headers |
| Router → specialists | ✅ Authz gate after routing (`authorize` node in `app/orchestration/graph.py`): routed departments ∩ the principal's departments, >1 department requires `analytics:cross_department`; denied requests never reach retrieval or a model (tested). Clarification choices go back through the same gate |
| Agents → SQL Server | ✅ Text-to-SQL agents ([text-to-sql.md](text-to-sql.md)): only the caller's visible department catalog reaches prompts, memory and validation; SQLGlot validation (single SELECT, no DML/DDL/EXEC/INTO/variables/table hints/table functions/cross-database names/system functions, table + column allowlist per caller, no `SELECT *`, enforced `TOP`); execution only via the central executor as `edi_reader` (local: `EXECUTE AS USER`), timeout, row cap, SQLSTATE-only errors; start-up refuses SQL agents when that identity could write or change the schema. SQL visible only with `sql:view`. ⏳ per-department database users |
| Dashboards → SQL Server | ✅ Static parameterized queries in `app/dashboards/` run only via `app/database/executor.py`: timeout, row cap, rollback, generic errors, and a first-line statement guard (single comment-free SELECT/WITH, no write/exec/`INTO`/`OPENROWSET`/`xp_`/`sp_` keywords). The guard is not a SQL validator — model-generated SQL must also pass SQLGlot validation (Phase 3). ✅ Azure: contained read-only user `edi_reader` (SELECT on Sales/Production/Purchasing/HumanResources, DENY on credit-card and job-candidate tables, `db_denydatawriter`), encrypted connection; ⏳ per-department logins and curated views |
| Agents → documents | ✅ `DepartmentRetriever` re-checks the department, then Azure AI Search runs with an OData pre-filter on `department` and `required_permission` (built from enums, deny by default); out-of-filter results are dropped. An optional year filter is appended with `and` (integer from code), never replacing the access filter. Retrieved text is treated as untrusted and screened by Prompt Shields (see [agentic-rag.md](agentic-rag.md), [guardrails.md](guardrails.md)) |
| User → models | ✅ Input guardrails before any model, the router or the history: PII per type redacted or the question refused; Prompt Shields refuses prompt attacks (fail closed by default). Output guardrails: groundedness check by a guard model, PII masking of answers, snippets, result cells and streamed tokens. Token budgets per question and per user/day (429 `budget_exceeded`). See [guardrails.md](guardrails.md) |
| Dashboards | ✅ Per-department endpoints `/api/v1/dashboards/{sales,hr,purchasing}/*` require the department's read permission (re-checked in each service), server-side filtering with validated parameters. HR pay and gender queries run only with `hr:sensitive:read`; pay averages for departments smaller than 5 employees are suppressed, and the gender split is company-wide only (never per department) and suppressed when any category, including an empty one, is below 5. `/api/v1/dashboards/overview` returns only permitted departments; the combined revenue-vs-spend view requires `Principal.can_access_departments` (both departments + `analytics:cross_department`) |
| Monitoring | ✅ `/platform/models` exposes provider/model only (never URLs/keys); ⏳ traces without prompts/CoT |

## Roles and permissions (source: `backend/app/security/permissions.py`)

| Role | sales:read | hr:read | hr:sensitive:read | purchasing:read | analytics:cross_department | knowledge:manage | monitoring:read | sql:view |
|---|---|---|---|---|---|---|---|---|
| sales_analyst | ✅ | | | | | | | |
| hr_analyst | | ✅ | | | | | | |
| hr_manager | | ✅ | ✅ | | | | | |
| purchasing_analyst | | | | ✅ | | | | |
| executive | ✅ | ✅ | | ✅ | ✅ | | | |
| knowledge_admin | | | | | | ✅ | | |
| platform_admin | | | | | | | ✅ | ✅ |

Notes:
- Unknown roles grant nothing. Admin roles do **not** imply data access.
- Holding two department roles does not permit combining them; cross-department aggregation requires `analytics:cross_department`.
- `sql:view` only reveals the SQL behind database answers the user may already see (with a department role); it grants no data access.

## SQL data-access matrix (AdventureWorks, Phase 2-4)

| Department | Allowed schemas / objects | Restricted (requires extra permission or never) |
|---|---|---|
| Sales | `Sales.*` (orders, details, territory, customer, store, special offer), `Production.Product`, `Production.ProductSubcategory`, `Production.ProductCategory`; sales person names only via `Sales.vSalesPersonSalesByFiscalYears` (name, title, territory) | `Sales.CreditCard`, `Sales.PersonCreditCard`, `SalesOrderHeader.CreditCardID`/`CreditCardApprovalCode`/address IDs, `SalesPerson.Bonus`/`CommissionPct` (never); `Person.*` incl. e-mail, phone, address (never) |
| HR | `HumanResources.Department`, `HumanResources.Employee` (non-sensitive columns), `HumanResources.EmployeeDepartmentHistory`, `HumanResources.Shift`, `HumanResources.vEmployeeDepartment` (department and job title) | `HumanResources.EmployeePayHistory`, `Employee.BirthDate`, `MaritalStatus`, `Gender`, `LoginID`, employee first/last names → `hr:sensitive:read` only; `Employee.NationalIDNumber`, `HumanResources.JobCandidate`, contact views (never) |
| Purchasing | `Purchasing.*` (vendors, purchase orders, product vendor, ship method), vendor business locations via `Purchasing.vVendorWithAddresses`, `Production.Product*`, `Production.ProductInventory`, `Production.Location` | Vendor contact PII (`Purchasing.vVendorWithContacts`, `Person.*`) (never) |

Enforced in four layers: (1) SQL Server read-only user `edi_reader` with `db_denydatawriter` and column-level DENY on never-available columns ([migration 003](../../database/migrations/003_deny_never_columns.sql); per-department users planned); (2) the department catalogs (`backend/app/text_to_sql/catalogs/*.yaml`, the allowlist) and SQLGlot validation of tables and columns per caller, resolved against all real columns of each table; (3) **aggregate-only** HR data: `Rate`, `Gender`, `BirthDate` and `MaritalStatus` are accepted only inside aggregates of groups with `HAVING COUNT(*) >= 5`, never in filters, group keys or plain output (enforced by the validator, mirroring the dashboards' small-group suppression); (4) executor timeout/row cap. Scenario 6 ("Show employee salary information" by a Sales user) is denied at the routing authz gate before any SQL generation; `EmployeePayHistory` would be rejected again by the validator (not in the caller's catalog) and is unavailable to `hr_analyst` as well. Earlier answers built on `hr:sensitive:read` data are hidden from the conversation history once the user no longer holds that permission.

## RAG document access (implemented; see [agentic-rag.md](agentic-rag.md))

- Every chunk stores `department`, `required_permission` and `synthetic`. Document metadata whose
  permission does not belong to its department is rejected at ingestion. HR documents may require
  `hr:sensitive:read`.
- Retrieval filters inside Azure AI Search (`search.in(department, ...) and
  search.in(required_permission, ...)`, vector pre-filtering); unauthorized chunks are never
  returned, let alone placed in prompts. Empty permission sets raise instead of querying.
- The assistant API requires a department read permission; conversation threads are derived from
  the authenticated subject, so conversations cannot be read or resumed by other users.
- Ingestion files: extension + content validation (PDF magic, Office ZIP parts without
  `vbaProject.bin`, HTML sniffing, image magic, UTF-8 text), size limit, corpus paths must stay
  inside the corpus root. ⏳ Upload endpoint for `knowledge:manage`.
- Prompt-injection mitigation: retrieved text delimited and labelled untrusted (closing tags
  neutralised); passages with injected instructions removed by Prompt Shields before grading;
  user prompt attacks refused; models have no tools; outputs are structured; citations must
  reference provided documents and unknown markers are removed.
- Runtime least privilege on Azure: the API identity has only *Search Index Data Reader* and
  *Cognitive Services User* on the Content Safety account; index writes and Document
  Intelligence use operator credentials during ingestion.

## Secrets

Environment variables locally (`.env`, git-ignored; `.env.example` has no values). Azure: Key Vault + managed identity. `SecretStr` for keys/DSNs. gitleaks in pre-commit and CI.

## Audit and observability

JSON logs with request ID; authorization denials logged with subject and missing permissions (no tokens). Phase 9 adds an audit log of route, tables/documents accessed and outcome.
