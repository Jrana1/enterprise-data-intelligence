# 0008. Guardrails: Prompt Shields, PII policy, groundedness check and budgets

- Status: Accepted
- Date: 2026-12-25

## Context

The assistant answers from department documents and databases. Authorization is enforced in code
(ADR 0003), but four risks were not covered: personal identifiers typed into questions reaching
the models, router, logs and history; prompt attacks in questions and instructions injected into
retrieved documents; answers that are not supported by their sources; and unbounded model cost
per user. Azure AI Content Safety offers Prompt Shields and groundedness detection; the
subscription allows F0 in Poland Central, where groundedness detection is not offered (and F0
has no groundedness at all).

## Decision

- Two new graph nodes: `input_guard` before `intake` and `output_guard` after `synthesize`. Both
  are deterministic code; their outcomes are fixed refusals, notes and flags, never model-written.
- Prompt Shields (Azure AI Content Safety F0, Terraform, managed identity) screens user questions,
  clarification text and retrieved passages; failures fail closed by default.
- PII handling uses LangChain's redaction rules and strategies plus own detectors for phone
  numbers, IBANs and SSNs, with a per-type policy for questions (redact or block) and answers
  (mask or redact, including streamed tokens).
- Groundedness is checked by a separately configured guard model with a structured verdict over
  the full cited passages and result tables; unsupported answers are annotated (default) or
  withheld. No model is substituted silently: without `EDI_GUARD_MODEL__*` the check is off.
- Token budgets per question (LangChain usage callback that refuses further calls) and per user
  and UTC day (tokens, optional cost with configured prices), enforced in the API with 429
  `budget_exceeded`.

## Consequences

- Each answered question costs one more model call (guard model) and Prompt Shields requests
  (F0: 5 requests/s, shared by all users of a replica).
- Pattern-based PII detection does not find names or free-text personal details.
- Streaming shows text with a short delay (64 characters held back for masking), and a streamed
  answer can be annotated or withheld after the fact check.
- Budgets and the usage ledger are per process and reset on restart; a shared store (e.g. Redis)
  is needed for exact limits across replicas.
- Prompt Shields does not detect every injected instruction; untrusted-document prompting,
  citation validation and authorization stay in place.
