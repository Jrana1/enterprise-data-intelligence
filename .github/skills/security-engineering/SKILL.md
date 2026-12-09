---
name: security-engineering
description: Security engineering practices for this platform - OIDC auth, RBAC policy-as-code, data-access matrix, SQL/RAG/dashboard boundaries, prompt-injection defences, secrets, audit logging. Use when adding permissions, endpoints, data sources or anything touching trust boundaries.
---

# Security engineering

Source of truth: `docs/architecture/security.md` and `backend/app/security/permissions.py`.

## Principles
- Deny by default; unknown roles grant nothing.
- **The LLM is never a security control.** Model output is untrusted input to be validated.
- Enforce at every layer: API dependency → orchestration authz gate → SQL executor / retrieval
  query → response shaping.
- Least privilege: per-department read-only SQL logins; Postgres role without DDL for the app.

## Adding a permission or role
1. Add to `Permission` / `ROLE_PERMISSIONS`; keep the matrix in `security.md` in sync.
2. Add the role to `infra/keycloak/realm-edi.json` if it is a demo role.
3. Tests: allowed and denied cases, including cross-department combinations.

## Checklists
- **Endpoints**: authenticated; `require_permissions`; input constraints; generic errors.
- **SQL**: see `secure-text-to-sql` skill.
- **RAG**: ACL in query; upload validation; retrieved content delimited and marked untrusted;
  no tool execution triggered by document text.
- **Dashboards**: server-side filtering; KPI endpoints per department; cross-department aggregates
  require `analytics:cross_department`.
- **Secrets**: env/secret store only (Azure Key Vault later); `SecretStr`; never logged/returned.
- **Audit log**: who, what (question hash, route, tables/documents accessed), outcome, request ID.
- **Monitoring**: no prompts, credentials, or chain-of-thought.

## Tooling
`pip-audit`, `npm audit --audit-level=high`, gitleaks, CodeQL (`.github/workflows/security.yml`).
Use the `security-reviewer` agent each phase and record what it actually reported.
