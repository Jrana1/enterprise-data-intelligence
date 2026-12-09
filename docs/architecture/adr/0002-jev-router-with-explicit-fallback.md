# 0002. Jev as routing model with explicit fallback

- Status: Accepted
- Date: 2026-12-09

## Context
The specification requires Jev for routing and Mistral for specialist work, and requires verification before use. Verification (see [model-integration.md](../model-integration.md)) showed Jev is TypeSafe AI's System One model: typed Choice/Noul/Score answers with calibrated confidence via `POST /v1/systemone`, no text generation, early access only, not a LangChain chat model.

## Decision
- Implement a `Router` protocol returning a validated `RoutingDecision`.
- Jev adapter: Noul per department (multi-label) + Choice for capability, mapped to the decision in code using confidence thresholds.
- Default fallback `fail_closed`; optional `specialist_llm` fallback must be enabled explicitly and is always recorded as `router_source`.
- Router output is advisory: authorization is re-checked by code after routing.

## Consequences
Routing is fast and type-safe and cannot hallucinate labels. Jev access depends on an early-access key; without it the system fails closed rather than silently using another model. Evaluation reports must state which router produced each decision.
