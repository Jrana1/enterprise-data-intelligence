# 0003. Authorization enforced in code at every boundary

- Status: Accepted
- Date: 2026-12-09

## Context
LLMs can be manipulated (prompt injection, misrouting). The spec forbids relying on the LLM for security boundaries.

## Decision
RBAC is policy-as-code (`app/security/permissions.py`). Enforcement points: API dependencies, post-routing authz gate, SQL validator + per-department read-only DB logins, ACL in retrieval queries, server-side dashboard filtering. Cross-department aggregation requires an explicit permission.

## Consequences
Defence in depth: a misroute or injected instruction cannot expose data the principal is not entitled to. Each new data source requires updates to the permission matrix, DB grants and tests.
