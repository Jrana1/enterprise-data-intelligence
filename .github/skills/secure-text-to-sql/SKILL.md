---
name: secure-text-to-sql
description: Rules and recipe for Text-to-SQL on SQL Server/AdventureWorks - department schema metadata, business glossary, SQLGlot validation, allowlists, centralized read-only execution, bounded correction. Use when touching backend/app/text_to_sql, SQL agents or database access.
---

# Secure Text-to-SQL

## Pipeline
1. **Schema retrieval**: load department metadata from `backend/app/text_to_sql/catalogs/<dept>.yaml` (shipped with the backend image; `DepartmentCatalog.visible_to(principal)`)
   (tables, columns, descriptions, joins, glossary terms, sensitivity). Only metadata the principal
   may see is put into the prompt.
2. **Generation** (Mistral, structured output): `{sql, tables_used, assumptions, glossary_terms}`.
   Dialect: T-SQL (`TOP`, not `LIMIT`).
3. **Validation (SQLGlot, `read="tsql"`)** — reject unless all hold:
   - exactly one statement; root is `Select` (CTEs/unions of selects allowed);
   - no DML/DDL/`EXEC`/`INTO`/`OPENROWSET`/`OPENQUERY`/`xp_`/`sp_`/system catalogs;
   - every table in the department allowlist; every column allowed for the principal
     (sensitive columns require e.g. `hr:sensitive:read`); `SELECT *` expanded or rejected;
   - cross-department tables only with `analytics:cross_department`;
   - inject/enforce `TOP (max_result_rows)`.
4. **Execution**: only `app/text_to_sql/executor.py` runs SQL, with a per-department read-only
   SQL login, statement timeout, row cap, parameterized filters. Record latency, row count, outcome.
5. **Correction**: at most N attempts; pass validator rule IDs / DB error class back to the model.
6. **Result**: typed columns + rows + the executed SQL for display/audit.

## Never
- Execute model output directly, build SQL by string concatenation with user values, trust the
  model to apply permissions, or expose DB error messages to users.

## Tests
Table-driven validator tests for each forbidden construct (including comment/obfuscation tricks),
allowlist and column-sensitivity tests per role, executor timeout/row-cap tests, and
`evaluation/sql/*.jsonl` comparing result sets with expected results from real queries.
