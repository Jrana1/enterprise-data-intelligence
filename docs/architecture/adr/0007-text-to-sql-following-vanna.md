# 0007. Text-to-SQL agents following Vanna, inside the LangGraph orchestrator

- Status: Accepted
- Date: 2026-12-24

## Context

The assistant answered from documents only. Data questions (revenue, headcount, vendor spend)
need SQL over AdventureWorks. Vanna is a widely used Text-to-SQL design: an agent with
user-aware tools, a memory of verified question-SQL pairs plus DDL and documentation retrieved by
similarity, and streamed tables/charts. Its repository was archived in March 2026, it brings its
own agent loop, user model and server, and it does not validate generated SQL against per-role
column allowlists.

## Decision

Re-implement Vanna's architecture inside the existing LangGraph orchestrator instead of depending
on the `vanna` package:

- department SQL agents as LangGraph subgraphs with tools (`run_sql`, `describe_tables`,
  `search_examples`, `propose_chart`), dispatched by the router's capability (SQL/ANALYTICS;
  HYBRID runs the document and SQL agents in parallel);
- agent memory in a second Azure AI Search index, trained from reviewed department catalogs
  (YAML); successful user queries become *pending* items that a reviewer approves;
- every tool call is user-aware: the principal from the runtime context restricts catalog,
  memory and validation; SQLGlot validates before the central read-only executor runs anything;
- charts are specs rendered by the frontend (no generated plotting code);
- the SQL is shown only to holders of a new `sql:view` permission (`platform_admin`).

## Consequences

- One security model for documents and data (deny by default, enforced in code at each layer).
- Catalogs must be maintained by hand and the memory re-trained after changes; this is also the
  review point for what the model may see.
- Pending memory needs write access to the memory index; on Azure it stays off until a narrow
  role is granted.
- Answer shape varies (rankings vs. single rows), which the evaluation measures with both strict
  and value-based metrics.
- Per-department database users and code-enforced small-group suppression for pay remain open.
