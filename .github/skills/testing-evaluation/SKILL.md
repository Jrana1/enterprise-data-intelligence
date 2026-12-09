---
name: testing-evaluation
description: Testing and evaluation strategy - pytest/Vitest/Playwright layout, fixtures, security tests, and JSONL evaluation datasets for routing, SQL, RAG and security with real-run metrics. Use when writing tests or evaluation cases.
---

# Testing & evaluation

## Layout
| Layer | Location | Tooling |
|---|---|---|
| Backend unit | `backend/tests/unit` | pytest |
| Backend API | `backend/tests/api` | pytest + TestClient, `make_token` fixture |
| Backend integration | `backend/tests/integration` (`@pytest.mark.integration`) | real DBs via compose |
| Frontend unit | `frontend/tests/unit` | Vitest + Testing Library |
| E2E | `frontend/tests/e2e` | Playwright |
| Evaluation | `evaluation/{routing,sql,rag,security}` | JSONL + runner |

## Rules
- Unit tests: no network, no real LLM; stub interfaces. Deterministic.
- Each security rule has a negative test (401/403/denied route/rejected SQL/absent document).
- Never edit expected outcomes to make a run pass; never report metrics you did not compute.

## Evaluation datasets (JSONL, one case per line)
```json
{"id": "route-001", "question": "...", "roles": ["sales_analyst"],
 "expected": {"route": "SALES", "departments": ["SALES"], "capability": "SQL", "authorized": true}}
```
- Routing: department & capability accuracy, multi-department, hybrid, ambiguous, unsupported,
  unauthorized (expected `"authorized": false`).
- SQL: expected result set (or checksum) computed by a reviewed reference query.
- RAG: expected document/chunk IDs, required facts, unauthorized documents that must not appear.
- Reports: write to `evaluation/results/<date>-<suite>.json` with config (models, versions).
