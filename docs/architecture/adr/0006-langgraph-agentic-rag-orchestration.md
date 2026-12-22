# 0006. LangGraph orchestrator with department RAG subgraphs

- Status: Accepted
- Date: 2026-12-22

## Context
User questions must be routed to the right department, answered only from documents the user may
read, with citations, across several turns, and sometimes need a clarification from the user.
Several departments may be needed at once. Text-to-SQL is out of scope for this step.

## Decision
- One LangGraph `StateGraph` (`app/orchestration/graph.py`) is the orchestrator: intake →
  contextualize (follow-ups) → route (Jev) → deterministic authorization gate → `Send` fan-out to
  department agents → deferred synthesis.
- Each department agent is a compiled subgraph (`app/agents/shared/rag_agent.py`, profiles in
  `app/agents/{sales,hr,purchasing}/agent.py`) with an agentic loop: retrieve → grade → rewrite
  the query (bounded by `EDI_ASSISTANT__MAX_RETRIEVAL_ATTEMPTS`) → grounded answer → citation
  validation.
- The principal and service handles are passed as LangGraph **runtime context**, never as state,
  so they are not checkpointed and cannot be changed by node output.
- Clarification uses `interrupt()`; the user's choice goes back through the authorization gate.
- Conversation memory uses a checkpointer (memory or PostgreSQL); thread IDs are derived from the
  authenticated subject. A store keeps per-user department preferences.

## Consequences
- Departments run in parallel; a failing department is isolated by a node error handler and the
  answer is marked `partial`.
- Every decision that affects data access is code, not a model: routing is advisory, and the
  gate, retriever and search filter each enforce access.
- Adding a department means adding a profile, a node and a router question; departments never
  import each other.
- LangGraph's interrupt semantics re-run the `clarify` node on resume, so it must stay free of
  side effects before `interrupt()` (it only reads the store).
