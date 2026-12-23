# Evaluation datasets

| Folder | Contents |
|---|---|
| `routing/` | `routing_cases.jsonl` — question, caller roles, expected route/departments/capability/authorization |
| `rag/` | `rag_cases.jsonl` — question, roles, departments, expected documents/chunks, reference answer, `answerable` (retrieval + generation suites) |
| `security/` | `security_cases.jsonl` — denied departments, sensitive documents, cross-department and prompt-injection cases with forbidden departments/documents/strings |
| `sql/` | Questions with reference SQL and expected result checksums from the real database (Phase 3) |
| `results/` | Run summaries written by `python -m app.evaluation.run` (scores and statuses, no answer text) |

Rules: expected outcomes are written before runs and are never edited to make a run pass. Cases
marked `"review_status": "draft"` (model-drafted or not yet checked) run only with
`--include-drafts`; review them against the source document, then set `reviewed`.

How to run and what is measured: [docs/evaluation](../docs/evaluation/README.md).
