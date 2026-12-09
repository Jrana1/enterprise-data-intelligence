---
name: langgraph-orchestration
description: How to build the LangGraph multi-agent workflow - typed state, node responsibilities, two-level routing with Jev, authorization gates, parallel specialist execution and tracing. Use when working in backend/app/orchestration or backend/app/agents.
---

# LangGraph orchestration

## Workflow (spec §6)
`intake → authenticate/authorize → department_router → capability_router → authz_gate →
dispatch (Send to specialists, parallel when independent) → retrieve schema/docs →
generate SQL / RAG → validate → execute → aggregate → answer → verify evidence → format`.

## Rules
- **Typed state**: one `TypedDict`/Pydantic state in `app/orchestration/state.py`. Use reducer
  annotations (`Annotated[list[Evidence], operator.add]`) for fields written by parallel branches.
- **Deterministic edges** whenever the next step is known. The only model-driven branches are the
  router decisions, and even those are post-processed by code.
- **Authorization gate after routing**: intersect `RoutingDecision.departments` with
  `principal.departments`; require `analytics:cross_department` for >1 department
  (`Principal.can_access_departments`). Denied → refusal response, no specialist invoked, nothing
  sent to an LLM.
- **Router contract**: `app/agents/routing/contracts.py` (`Router` protocol, `RoutingDecision`).
  Jev adapter calls `POST {base_url}/systemone` with `model`, `state` (question + dashboard context)
  and questions:
  - `Noul` per department ("The question requires SALES data or documents") → multi-label;
    departments with noul ≥ threshold are selected.
  - `Choice` for capability (SQL/RAG/ANALYTICS/HYBRID/CLARIFICATION) with descriptive criteria.
  - Low confidence (< `min_confidence`) → CLARIFICATION, or the explicit `specialist_llm` fallback
    if configured. Record `router_source` and confidences in state and spans.
- **Specialists** are per department (`sales/`, `hr/`, `purchasing/`): SQL, RAG, Analytics agents.
  They do not call each other; the graph composes them.
- **SQL correction loop** bounded (max N retries), feeding only validator/DB error *codes*,
  never raw data from unauthorized sources.
- **Tracing**: one span per node (`edi.node=<name>`), attributes for department, capability,
  agent, latency, validation outcome. Never put prompts, PII or reasoning in span attributes.

## Testing
Stub `Router`, chat models and executors; assert the graph path taken and that denied requests
never reach specialist nodes. Routing quality is measured with `evaluation/routing/*.jsonl`.
