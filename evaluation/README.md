# Evaluation datasets

| Folder | Contents | Phase |
|---|---|---|
| `routing/` | `routing_cases.jsonl` — question, caller roles, expected route/departments/capability/authorization | 1 (dataset), 9 (runner) |
| `sql/` | Questions with reference SQL and expected result checksums from the real database | 3 |
| `rag/` | Questions with expected chunk IDs, required facts, forbidden documents | 5 |
| `security/` | End-to-end denied scenarios | 8 |

Rules: expected outcomes are written before runs and are never edited to make a run pass. Results go to `evaluation/results/` with model versions and commit SHA.
