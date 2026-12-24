# Text-to-SQL agents

Status: implemented (backend, assistant API and chat UI). Department SQL agents answer data
questions over Microsoft AdventureWorks (SQL Server) inside the LangGraph assistant; questions that
need both documents and data run the document (RAG) and SQL agents in parallel. Decision:
[ADR 0007](adr/0007-text-to-sql-following-vanna.md).

The design follows [Vanna](https://github.com/vanna-ai/vanna) (2.0: user-aware agent with tools,
agent memory of verified question-SQL pairs, streamed tables and charts; 0.x: "training" on DDL,
documentation and question-SQL pairs retrieved by similarity), re-implemented inside this
platform's LangGraph orchestrator so authentication, authorization, validation and execution stay
in this repository's code.

## Mapping to Vanna

| Vanna | Here |
|---|---|
| `vn.train(ddl=, documentation=, question=, sql=)` | Department catalogs `backend/app/text_to_sql/catalogs/<dept>.yaml` → training items (`training.py`) → `python -m app.text_to_sql.memory_cli train` |
| Vector store of training data, agentic retrieval | Azure AI Search index `edi-sql-memory` (`memory.py`): similar question-SQL pairs, relevant tables (DDL ranking), notes; filtered by department, the caller's permissions and `status eq 'approved'` |
| `Agent` + `ToolRegistry`, LLM service | LangGraph subgraph `app/agents/shared/sql_agent.py` (one per department), Mistral via LangChain (`EDI_SQL_MODEL__*`) with tool calling |
| `RunSqlTool` (user-aware), `SqlRunner` | `SqlToolbox.run_sql` (`toolbox.py`): SQLGlot validation against the caller's catalog, then the central read-only executor |
| Memory tools (`search_saved_correct_tool_uses`, `save_question_tool_args`) | Tools `search_examples`, `describe_tables`; successful queries saved as **pending** memory, used only after review (`memory_cli approve`) |
| `VisualizeDataTool` (Plotly code) | Tool `propose_chart` returns a chart *spec* (type, x, y) checked against the result columns; the frontend renders it with Recharts. No generated code is executed |
| `UserResolver`, `User.group_memberships` | Entra ID / OIDC principal and `app.security.permissions` roles, in the LangGraph runtime context (never in state) |
| SQL shown to admins only | `sql:view` permission (role `platform_admin`); the API removes SQL for everyone else |
| Streaming components (progress, table, chart, summary) | SSE progress events (`sql_context`, `sql_attempt`), `answer.data[]` with columns, rows and chart; chat renders table, chart, CSV download |
| Lifecycle hooks, audit | Rate limiter and LangSmith traces (SQL and results in traces, metadata-only mode available) |

## Flow

```mermaid
flowchart LR
  Q[Question] --> R[route: Jev capability]
  R -->|SQL / ANALYTICS| A[authorize]
  R -->|HYBRID| A
  A -->|Send| S[dept_sql_agent]
  A -->|Send, HYBRID| D[dept_agent RAG]
  subgraph S[SQL agent subgraph]
    P[prepare: memory retrieval] --> G[agent: SQL model + tools]
    G -->|tool calls| T[tools: run_sql / describe_tables / search_examples / propose_chart]
    T --> G
    G --> F[finalize: answer, table, chart, pending memory]
  end
  T -->|validated SQL| V[SQLGlot validator] --> E[read-only executor, EXECUTE AS edi_reader]
  S --> Y[synthesize]
  D --> Y
```

- Routing: capability `SQL`/`ANALYTICS` → SQL agent, `RAG` → document agent, `HYBRID` → both,
  each told which part it answers. Without Text-to-SQL (no DSN, no SQL model or failed privilege
  check) database questions fall back to documents with a note.
- prepare: retrieves approved examples and ranked tables for the caller; the prompt contains the
  DDL of those tables **rendered from the caller's visible catalog**, the notes the caller may
  read, the join list and the examples. Memory outage → visible catalog and catalog examples.
- agent/tools loop: at most `EDI_TEXT_TO_SQL__MAX_ATTEMPTS` failed `run_sql` calls and
  `MAX_ATTEMPTS + 3` rounds; failures return a rule ID (validator) or SQLSTATE class with a hint
  (database), never database text. Rows shown to the model are capped
  (`EDI_TEXT_TO_SQL__ROWS_FOR_MODEL`); all rows (up to `MAX_RESULT_ROWS`) go to the user.
- finalize: answered only with a successful query and an answer; the last successful result is
  `DepartmentResult.data` (ref e.g. `SD1`); model reasoning is dropped before messages are stored
  or sent back.
- synthesis: database results count as evidence like citations; the combined answer keeps
  database figures, document facts and interpretation apart; a note states that figures come from
  the AdventureWorks sample database.

## Security layers

| Layer | Enforcement |
|---|---|
| Routing gate | Department access and `analytics:cross_department` checked before any agent runs (unchanged) |
| Catalog | Only tables/columns listed in the department catalog exist for the agent; columns/tables gated by `hr:sensitive:read` are removed for other callers (`DepartmentCatalog.visible_to`) before anything reaches a prompt, the memory filter or the validator. Credit cards, addresses, contact data, national IDs, compensation and job candidates are never listed |
| Memory | Every item carries the permission computed in code (example SQL validated per permission level; notes/DDL checked for gated names); retrieval filters by department, permissions and status in the search query |
| Validator (`validator.py`) | One SELECT (CTE/UNION allowed); no DML/DDL/EXEC/INTO, variables, table hints, table functions, cross-database names, non-allowlisted functions; tables and columns resolved by SQLGlot's qualifier against the caller's allowlist; `SELECT *` rejected; `TOP` enforced; the executed SQL is re-generated from the validated tree |
| Executor | Statement guard, timeout, row cap, rollback, generic errors with SQLSTATE only; optional `EXECUTE AS USER` (local) |
| Database user | `edi_reader`: SELECT on the four schemas, DENY on credit cards and job candidates, `db_denydatawriter`. Start-up check: if the identity for generated SQL is `db_owner`, `db_datawriter` or `db_ddladmin`, or not `db_denydatawriter`, the SQL agents stay disabled |
| Output | SQL only for `sql:view`; result rows only for the asking user (checkpointed with the conversation, hidden again if the user loses department access) |

Known limits: small-group suppression for pay (dashboards suppress groups < 5) is a catalog
instruction for the SQL model, not enforced in code; HR pay queries are only possible with
`hr:sensitive:read`. A single `edi_reader` serves all departments (per-department users are a
planned hardening); department separation of tables relies on the catalog and validator.

## Configuration and operations

| Setting | Purpose |
|---|---|
| `EDI_SQL_MODEL__*` | SQL model (Mistral, tool calling) |
| `EDI_DATABASE__MSSQL_DSN`, `__QUERY_TIMEOUT_SECONDS`, `__MAX_RESULT_ROWS` | Database and executor limits |
| `EDI_TEXT_TO_SQL__MEMORY_INDEX`, `__EXAMPLES_K`, `__TABLES_K` | Agent memory |
| `EDI_TEXT_TO_SQL__MAX_RESULT_ROWS`, `__ROWS_FOR_MODEL`, `__MAX_ATTEMPTS` | Result and correction limits |
| `EDI_TEXT_TO_SQL__SAVE_PENDING` | Store successful queries as pending memory |
| `EDI_TEXT_TO_SQL__EXECUTE_AS_USER` | Local SQL Server with Windows authentication: run generated SQL as `edi_reader` ([migration 002](../../database/migrations/002_local_edi_reader_without_login.sql)) |

```powershell
# from backend/: (re)train the memory after catalog changes
.\.venv\Scripts\python.exe -m app.text_to_sql.memory_cli train
# review queries saved from users (approve makes them retrievable examples)
.\.venv\Scripts\python.exe -m app.text_to_sql.memory_cli pending --department SALES
.\.venv\Scripts\python.exe -m app.text_to_sql.memory_cli show <id>
.\.venv\Scripts\python.exe -m app.text_to_sql.memory_cli approve <id>
```

Saving pending items needs write access to the memory index (admin key locally; on Azure the API
identity has only *Search Index Data Reader*, so saving fails softly and is logged until a
narrower write role is granted). Catalog changes: edit the YAML, run the catalog tests
(`tests/unit/test_text_to_sql_catalog.py`, `test_text_to_sql_validator.py`), then `train`.

Verified on 2026-12-24 (local SQL Server, `mistral-large-4-0`): single-department data answers in
9-18 s, a HYBRID documents + database answer in ~70 s; HR analysts are told pay data is not
available while HR managers get pay rates. Evaluation: [docs/evaluation](../evaluation/README.md)
(suite `sql`).
