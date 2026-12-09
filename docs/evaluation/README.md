# Evaluation strategy

Datasets live in [`evaluation/`](../../evaluation) as JSONL with expected outcomes. Metrics are only reported from real runs; results are stored with model/provider versions and the git commit.

| Suite | Metrics | Dataset |
|---|---|---|
| Routing | department accuracy, capability accuracy, multi-department recall, hybrid detection, clarification rate on ambiguous, unauthorized rejection (must be 100%) | `evaluation/routing/routing_cases.jsonl` |
| SQL | execution success, result-set accuracy vs. reference query, unauthorized query rejection, recovery after correction | `evaluation/sql/` (Phase 3) |
| RAG | context precision/recall, faithfulness, citation correctness, unauthorized retrieval rejection (must be 100%) | `evaluation/rag/` (Phase 5) |
| Security | denied scenarios end-to-end: no data returned, no LLM call with restricted content | `evaluation/security/` (Phase 8) |
| Dashboards | KPI values vs. reference SQL, filter behaviour, permissions, empty/error states | backend API tests + Playwright (Phase 2, 7) |

Reference values for SQL and KPIs are computed by reviewed SQL against the restored AdventureWorks database, never written by hand.
