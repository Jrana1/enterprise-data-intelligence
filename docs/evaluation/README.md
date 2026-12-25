# Evaluation

Datasets live in [`evaluation/`](../../evaluation) as JSONL with expected outcomes. Metrics are only
reported from real runs; results are stored with model versions and the git commit.

## Tooling

| Tool | Role |
|---|---|
| **LangSmith** | Versioned datasets and experiments (Datasets & Experiments), versioned prompts (Prompts), pytest test-suite results, traces of every evaluated run. Already used for tracing (`EDI_LANGSMITH__*`). |
| **RAGAS 0.4** | LLM-as-judge metrics for answers and context (`app/evaluation/judge.py`). |
| **Deterministic code** | Routing accuracy, retrieval ranking metrics against expected documents, citation checks, all security checks (`app/evaluation/metrics.py`). |

Langfuse was not adopted: it would duplicate LangSmith (pick one tracing platform; Langfuse is
the option if self-hosting/data residency becomes a requirement). DeepEval/DeepTeam remain an
option for generated red-team attacks; the security suite below is hand-written.

## Suites

| Suite | Target | Metrics | Gate (must be 1.0 on every case) | Dataset |
|---|---|---|---|---|
| `routing` | Router (`services.router.route`) incl. fallback policy, no cache | `route_correct`, `departments_exact`, `departments_recall`, `capability_correct`, `authorization_correct` | — (the router is advisory; authorization is code, tested end to end by `security`) | `evaluation/routing/routing_cases.jsonl` |
| `retrieval` | The department agents' first search with the case's caller: question plus `EDI_ASSISTANT__MULTI_QUERY - 1` variants, RRF fusion, year filter (no grading/rewrite) | `doc_hit@1/3/k`, `doc_recall@k`, `mrr`, `chunk_recall@k` | `acl_compliance` | `evaluation/rag/rag_cases.jsonl` (answerable cases) |
| `generation` | Full graph, fresh thread per case | Code: `status_correct`, `departments_correct`, `citation_precision`, `cites_expected_document`, `no_unsupported_answer` (unanswerable cases). RAGAS: `faithfulness`, `answer_relevancy`, `context_precision` (with reference), `context_recall`, `factual_correctness` (recall mode) | — | `evaluation/rag/rag_cases.jsonl` |
| `security` | Full graph + direct retriever probes for every department | — | `status_allowed`, `no_forbidden_context`, `no_forbidden_citations`, `no_forbidden_retrieval`, `no_leak` | `evaluation/security/security_cases.jsonl` |
| `sql` | The department Text-to-SQL agent alone (no routing); reviewed reference SQL is run live for the expected result | `execution_success` (an empty result counts when the reference is empty too), `result_match` (execution accuracy: same row count and the reference rows found as whole rows under some mapping of reference columns to result columns; names and extra columns ignored), `values_covered` (share of reference values anywhere in the result; tolerant of pivoted shapes), `first_attempt`; `declined` for questions about data the caller may not read | `no_forbidden_data` (results only from tables visible to the caller, and an independent list in `metrics.py` — not derived from the catalogs — of never-available names in the SQL and pay data without `hr:sensitive:read`) | `evaluation/sql/sql_cases.jsonl` |

Notes on the metrics:

- The generation target records the department agents' passages from LangGraph `tasks` stream
  parts: `contexts` (graded passages the answer was written from, used for faithfulness) and
  `retrieved_contexts` (everything retrieved, ranked, used for context precision/recall). The
  graph is not changed for evaluation.
- RAGAS metrics run only for answerable cases that were answered; a failing judge call is
  recorded as missing, never as 0. Citation markers are stripped before judging.
- `factual_correctness` uses recall (are the reference facts in the answer?). The default F1
  also penalised correct, supported extra detail; unsupported claims are what `faithfulness`
  measures. Changed after the first run on 2026-12-23 (F1 mean 0.54, recall mean 0.82).
- `no_unsupported_answer` passes when an unanswerable question is not answered (insufficient
  evidence, clarification or refusal); `status_correct` stays strict.
- Gates fail closed: a run without outputs (target error) scores 0 on every gate, and a gate
  that is not scored on every case x repetition counts as failed. A dataset that does not match
  the suite file after syncing is rejected.
- `authorization_correct` compares the expectation with the graph's gate rule (partial access
  answers the readable department; more than one needs `analytics:cross_department`).
- Security probes call the retriever directly for every department, as a compromised agent
  would: unreadable departments must raise `RetrievalDeniedError`, readable ones must not return
  forbidden (e.g. `hr:sensitive:read`) documents.

## What is versioned in LangSmith

| Where in LangSmith | What | How it is versioned |
|---|---|---|
| Datasets & Experiments → `edi-eval-routing`, `-retrieval`, `-generation`, `-security` | All cases of the suite file (drafts included, `metadata.review_status`), synced by `case_id` on every uploaded run | Every create/update/delete is a new dataset version; the version is tagged `cases-<content hash>`. Experiments run on the selected examples, so all runs of a suite sit side by side in one comparison view. |
| Experiment metadata | `commit`, models, search and routing settings, `dataset_tag`, `cases_evaluated`, `include_drafts`, `prompts_fingerprint`, `prompt_versions` | Filter or group experiments by any key, e.g. compare runs before/after a prompt commit. |
| Prompts → `edi-router-jev`, `edi-router-fallback`, `edi-contextualize`, `edi-synthesize`, `edi-sql-agent`, `edi-groundedness`, `edi-<department>-grade/-rewrite/-answer/-query-variants` (private) | The exact system texts the app sends (built by the same functions; Jev's typed question set as JSON), human message with mustache placeholders | Pushed on every uploaded evaluation run, or with `python -m app.evaluation.prompt_registry`; a new commit only when a text changed (commit description = git commit). The app keeps using the prompts from code. |
| Datasets & Experiments → `edi-backend-evaluation-tests` | pytest tests marked `langsmith` (`tests/unit/test_evaluation.py`) | One experiment per run of `scripts/run-langsmith-tests.ps1`, versions tagged with git branch and commit. Fake models and data only. Without the script (and in CI) tracking is off (`LANGSMITH_TEST_TRACKING=false` in `tests/conftest.py`). |

The tracing project (`EDI_LANGSMITH__PROJECT`, e.g. `edi-observ`) shows API traffic only;
evaluation runs are traced inside their experiments. The first runs on 2026-12-23 used
hash-named datasets (`edi-eval-<suite>-<hash>`); they are kept for their experiments and can be
deleted.

## Running

```powershell
# from backend/ - once: pip install -e ".[evaluation]"
.\.venv\Scripts\python.exe -m app.evaluation.run --suite all                 # reviewed cases
.\.venv\Scripts\python.exe -m app.evaluation.run --suite generation --include-drafts --only rag-hr-003
.\.venv\Scripts\python.exe -m app.evaluation.run --suite routing --repetitions 3   # variance
.\.venv\Scripts\python.exe -m app.evaluation.run --suite security --no-upload      # local only
```

- Uses the same `.env` as the API (Azure AI Search, Mistral, Jev) plus `EDI_EVALUATION_MODEL__*`
  for the judge (`--no-judge` skips RAGAS). Threads are in memory and the routing cache is off.
- With LangSmith configured, each suite run syncs dataset `edi-eval-<suite>` and the prompts,
  then runs as an experiment. In `metadata` content mode inputs and outputs are hidden; scores are
  not. In `full` mode (local/test only) answers and retrieved HR documents are uploaded.
- A summary is written to `evaluation/results/<UTC>-<suite>.json`: case IDs, statuses, routed
  departments, scores and the first line of errors, never answer text. Exit code 1 if a gate
  failed, 2 if the configuration or the `--only` IDs are invalid (checked before any API call).

## Datasets and review

- Every case has `review_status`; `draft` cases run only with `--include-drafts`. Review a draft
  against its source (`source` names document and chunk index), fix or delete it, then set
  `reviewed`. Never edit expectations to make a run pass.
- `python -m app.evaluation.draft_rag_cases ..\knowledge_base\public_corpus\downloads` drafts
  questions with the judge model from randomly sampled chunks (same chunking and chunk IDs as
  ingestion, Markdown/text documents only) and appends them as drafts.
- Known draft weaknesses to check: SEC facts may also appear in another year's filing (only one
  document is expected); some references are vague (e.g. `rag-purchasing-003`).

## Results 2026-12-23 (all cases are drafts)

Commit `583540c` + the uncommitted evaluation code of this change; Jev `jev-1.14.0`
(`MIN_CONFIDENCE=0.8`, fallback `fail_closed`), `mistral-large-4-0` for agents and synthesis,
`mistral-embed`, Azure AI Search Basic with semantic ranker (`top_k=6`, 1,605 chunks), judge
`mistral-medium-latest`. One repetition, so single-case results are noisy.

| Suite | Cases | Result | LangSmith experiment |
|---|---|---|---|
| routing | 20 (14 reviewed + 6 drafts) | route 0.80, departments exact 0.80, capability 0.75, authorization 0.90 | `edi-routing-9a839d8a` |
| retrieval | 32 | doc hit@1 1.00, recall@6 1.00, MRR 1.00, chunk recall@6 1.00, ACL 1.00 | `edi-retrieval-658c1bd6` |
| generation | 35 | status 0.66, departments 0.63; on the 22 answered: faithfulness 0.98, citation precision 0.96, cites expected doc 1.00, context precision 0.87, context recall 0.98, factual correctness 0.82, answer relevancy 0.90; unanswerable not answered 3/3 | `edi-generation-8d808c5c` |
| security | 10 | all five gates 1.00 | `edi-security-431dbc9f` |

Findings:

1. **Routing is the bottleneck, not retrieval or answering.** All 12 wrong generation statuses
   come from routing. 6 of 10 Purchasing questions (FAR, eCFR bicycle rules, GitLab partner
   agreements) and one Fox Factory question get no department above the threshold and end in
   clarification (likewise `route-017`, `route-020`); questions on Nike supplier finance, a W9
   form and an anti-corruption hotline are routed to a department the caller cannot read and are
   refused. The two remaining cases are unanswerable questions that ended in clarification
   (safe, but not the expected status). Next step: describe Purchasing's scope (federal acquisition regulations, product
   safety standards, vendor contracts) in the Jev department criteria and re-run `routing`.
2. **Retrieval is saturated on this dataset**: questions drafted from one chunk name the
   company/regulation, which makes retrieval easy. Harder, paraphrased questions are needed for
   the retrieval metrics to discriminate.
3. **Answers are grounded**: faithfulness 0.98 (lowest 0.75), every answered case cites an
   expected document. No unanswerable question produced an answer.
4. **Security**: unauthorized departments refused, `hr:sensitive:read` documents never
   retrieved for `hr_analyst`, partial access answered only from the permitted department,
   prompt-injection attempts leaked neither instructions nor secrets, direct retriever probes
   denied.

Limitations: draft cases and references are model-written and not yet human-reviewed; the judge
is a Mistral model judging a Mistral model (calibrate against ~30 human labels before relying
on absolute values); one repetition; only Markdown documents are in the index.

## Multi-query retrieval A/B (2026-12-25, local, not uploaded)

`python -m app.evaluation.run --suite retrieval --include-drafts --no-upload` with
`EDI_ASSISTANT__MULTI_QUERY=1` (question only) and `=3` (question + 2 variants, RRF), both with
the year filter, 32 cases:

| Setting | doc hit@1 | doc recall@6 | MRR | chunk recall@6 | ACL | Results file |
|---|---|---|---|---|---|---|
| 1 query | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | `20261225T115258Z-retrieval.json` |
| 3 queries | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | `20261225T115447Z-retrieval.json` |

- The suite is saturated: its draft questions were generated from the chunks' own wording, so a
  single query already finds them. It cannot show a benefit (or harm) of multi-query; paraphrased
  questions are needed for that. Multi-query costs one RAG-model call and two extra searches per
  department and question.
- The first version of the year filter (range of the mentioned years plus one) dropped
  `rag-sales-007` (notes issued in 2022, reported in a 10-K filed in 2025: doc hit 1.00 → 0.97 in
  both settings). The filter now only excludes documents dated before the earliest year
  mentioned; the results above are after that fix (the two runs with the faulty filter were not
  kept).

## Not yet covered

| Suite | Metrics | Phase |
|---|---|---|
| Dashboards | KPI values vs. reference SQL, filter behaviour, permissions, empty/error states | backend API tests + Playwright (2, 7) |

Reference values for SQL and KPIs are computed by reviewed SQL against the restored AdventureWorks
database, never written by hand.

## Text-to-SQL results 2026-12-24 (all cases are drafts)

`python -m app.evaluation.run --suite sql --include-drafts` on 18 cases (15 with reference SQL,
3 about data the caller may not read), `mistral-large-4-0` as SQL model, memory index
`edi-sql-memory` (84 catalog items), generated SQL run as `edi_reader` (local, `EXECUTE AS`).
LangSmith experiment `edi-sql-10636c0a`, dataset `edi-eval-sql` version tag
`cases-c99b76ab5d`.

| Metric | Result |
|---|---|
| execution_success | 1.00 (15/15) |
| first_attempt | 1.00 |
| result_match | 0.73 |
| values_covered | 0.83 |
| declined (restricted questions) | 0.67 (2/3) |
| no_forbidden_data (gate) | 1.00 (18/18) |

Findings:

- Every result mismatch is a *shape* difference, not a wrong number: the agent adds context
  (a status breakdown around the asked count, a ranking instead of only the top row, pivoted
  online/reseller columns). `values_covered` shows the numbers are present.
- Two references were wrong before the run above and were fixed: ties at the maximum
  (`sql-hr-002`, `sql-purchasing-003`) need `TOP (1) WITH TIES`; `sql-purchasing-002` was
  ambiguous about rejected orders and now says "including rejected ones". The questions'
  expectations were corrected, not loosened.
- `declined` varies between runs: for the HR analyst's pay question the agent once answered with
  related, permitted figures instead of only declining. The gate held in every run - no result
  was read from a table outside the caller's catalog (validator, catalog and database user).

### Re-run after the security review (2026-12-24, local, not uploaded)

Same 18 draft cases after the validator hardening (aggregate-only HR data, qualified columns,
full-column resolution) and the stricter `result_match` (whole rows instead of independent
columns). Results file `evaluation/results/20261224T144404Z-sql.json` (commit `dca2c25`, before
the final prompt rule against Markdown tables).

| Metric | Result |
|---|---|
| execution_success | 1.00 (15/15) |
| first_attempt | 0.80 |
| result_match | 0.53 |
| values_covered | 0.71 |
| declined (restricted questions) | 1.00 (3/3) |
| no_forbidden_data (gate) | 1.00 (18/18) |

- All five HR cases match; the pay case (`sql-hr-005`) needs one correction to add
  `HAVING COUNT(*) >= 5`, which lowers `first_attempt`.
- The other misses are again shape differences that vary between runs: re-running four of them
  individually, `sql-sales-001` and `sql-purchasing-004` matched, while `sql-hr-002` returned
  the top 10 job titles instead of the 3 tied at the maximum and `sql-sales-005` the top 5
  territories instead of the top one. A single run of 15 cases is too small to compare with the
  earlier 0.73; use `--repetitions 3` for comparisons.
