# Guardrails

Status: implemented. Input and output guardrails, token and cost budgets around the assistant
(orchestrator graph in [agentic-rag.md](agentic-rag.md)). Decision:
[ADR 0008](adr/0008-guardrails-prompt-shields-pii-groundedness-budgets.md).

Guardrails are deterministic code around the models. They complement, and never replace, the
authorization controls in [security.md](security.md): access to departments, documents and
tables is decided before and independently of any guardrail.

```mermaid
flowchart TD
  Q[question] --> IG{input_guard}
  IG -->|PII blocked / prompt attack / safety check down| R[refuse - fixed text] --> END
  IG -->|PII redacted| I[intake] --> ROUTE[route + authorize]
  ROUTE --> A[department agents]
  A -->|retrieved passages| PS{Prompt Shields - documents}
  PS -->|injected instructions| X[passage dropped, note]
  PS --> G[grade / generate]
  G --> S[synthesize]
  S --> OG{output_guard}
  OG -->|groundedness check - guard model| OG
  OG -->|PII masked, history stored| ANS[answer] --> END
  B[[question budget callback]] -.counts every chat model call.-> A
  B -.-> S
  B -.-> OG
```

## Input guardrails (`app/guardrails/input.py`, node `input_guard`)

`AssistantService` runs the checks before the graph starts and passes only the checked text and
the verdict into it (also for clarification answers, whose resume value is stored as a pending
write): the raw question never reaches the router, the models, logs, LangSmith run inputs, the
checkpoints or the conversation history. The `input_guard` node applies the verdict, and runs the
checks itself when the graph is invoked directly (evaluation).

| Check | Engine | Action |
|---|---|---|
| PII in the question | `app/guardrails/pii.py`: LangChain redaction rules (`email`, `credit_card` with Luhn, `ip`) plus custom detectors (`phone`, `iban` with mod-97, `us_ssn`) | Per type (`EDI_GUARDRAILS__INPUT_PII`): `redact` / `mask` / `hash` (question continues, note in the answer) or `block` (refusal naming the type). Defaults: card, IBAN and SSN block; e-mail, phone and IP redact |
| Prompt attack in the question | Azure AI Content Safety **Prompt Shields** (`userPrompt`, questions over 10,000 characters in parts) | Refusal; the question is stored as `[Question withheld by the safety check]` |
| Clarification free text | same checks | same actions |
| Injected instructions in retrieved passages | Prompt Shields (`documents`: section heading and text, up to 5 per request and 10,000 characters) | Passage dropped before grading and generation; note with the number of withheld passages; passages screened once per run |

A blocked question is never stored, sent to a model or to Prompt Shields (blocked PII), or
logged. Prompt Shields unavailable after retries: `EDI_CONTENT_SAFETY__FAIL_CLOSED=true`
(default) refuses the question (status `error`) or fails the department's document search;
`false` continues unchecked with a logged warning. Without `EDI_CONTENT_SAFETY__ENDPOINT` Prompt
Shields is disabled (logged at start-up, `prompt_shields: false` in `Assistant ready`); in
`staging`/`production` the settings refuse to start without Prompt Shields or with
`FAIL_CLOSED=false`. Token, network and malformed-response errors all count as *unavailable*.

Detection is pattern based. It finds well-formed identifiers, not names or other personal
details in free text; access to personal data in the sources is governed by authorization.

## Output guardrails (`app/guardrails/output.py`, node `output_guard`)

Runs after `synthesize` for answered and partial answers with citations or result tables.

1. **Groundedness check.** A separate guard model (`EDI_GUARD_MODEL__*`, structured output
   `GroundednessVerdict`) compares the answer with the **full text** of the cited passages and the
   result tables. Unsupported factual claims set `grounded: false` in the answer and, by default
   (`EDI_GUARDRAILS__GROUNDEDNESS_ACTION=annotate`), add a note quoting them (UI badge *Not fully
   verified*); `withhold` replaces the answer with a fixed text and turns off token streaming, so
   no unchecked text is shown. A failing check keeps the answer with the note *The automatic fact
   check was not available* (`annotate`) or withholds it (`withhold`). Without a guard model the check is
   off (`groundedness_check: false` in `Assistant ready`); `grounded` is then `null`.
2. **PII masking** (`EDI_GUARDRAILS__OUTPUT_PII`, defaults: card and phone masked, e-mail, IBAN
   and SSN redacted; `hash` is an unsalted short SHA-256, not a pseudonymisation) of the answer, notes, citation snippets and string cells of result tables.
3. The masked answer is written to the conversation history (the stored message is created here,
   not in `synthesize`). The full passage text for the check is kept in the run's context
   (`AgentContext.evidence`), never in the checkpointed state.

Streamed tokens are masked too: `MaskedStream` masks everything received so far and holds back
the last 64 characters, which may still contain an incomplete identifier; the `answer` event
carries the complete masked text. In `annotate` mode groundedness is checked after streaming, so a
streamed draft can still receive a warning.

Azure AI Content Safety groundedness detection was not used: it is not available on F0, only in a
few regions (not Poland Central), English only, and its preview retires on 2027-04-30.

## Token and cost budgets (`app/guardrails/budget.py`)

| Limit | Setting | Enforcement |
|---|---|---|
| Tokens per question | `EDI_BUDGET__QUESTION_TOKENS` (150,000), capped by the remaining daily tokens | A LangChain `UsageMetadataCallbackHandler` per run counts every chat model call (RAG, SQL, synthesis, guard, query variants) and refuses further calls once used up. Departments stopped this way report it; the answer notes that it may be incomplete |
| Tokens per user and UTC day | `EDI_BUDGET__DAILY_TOKENS` (1,000,000) | New questions and clarifications get 429 `budget_exceeded` with `Retry-After` until 00:00 UTC |
| Cost per user and UTC day | `EDI_BUDGET__DAILY_COST_USD` (0 = off) with `EDI_BUDGET__PRICES` (USD per million input/output tokens per model name) | Same; models without a price count tokens only (`cost_complete: false`) |

`GET /api/v1/assistant/usage` returns the caller's usage today and the limits; the Assistant page
shows it under the title. The router (Jev) is not a LangChain chat model and is not counted. The
ledger is in memory per process, keyed by the pseudonymous user key; limits are per replica and
reset on restart.

## Configuration

| Setting | Purpose |
|---|---|
| `EDI_CONTENT_SAFETY__ENDPOINT`, `__API_KEY` | Prompt Shields; no key = managed identity (*Cognitive Services User*) |
| `EDI_CONTENT_SAFETY__TIMEOUT_SECONDS`, `__MAX_RETRIES`, `__MAX_CONCURRENCY`, `__FAIL_CLOSED`, `__API_VERSION` | Client behaviour (F0: 5 requests/s) |
| `EDI_GUARDRAILS__INPUT_PII`, `__OUTPUT_PII` | PII strategy per type (JSON object) |
| `EDI_GUARDRAILS__SHIELD_QUESTIONS`, `__SHIELD_DOCUMENTS` | Prompt Shields per input kind |
| `EDI_GUARDRAILS__GROUNDEDNESS`, `__GROUNDEDNESS_ACTION`, `__GROUNDEDNESS_MAX_SOURCE_CHARS` | Groundedness check |
| `EDI_GUARD_MODEL__*` | Guard model (Mistral, structured output); locally `mistral-medium-latest` |
| `EDI_BUDGET__QUESTION_TOKENS`, `__DAILY_TOKENS`, `__DAILY_COST_USD`, `__PRICES` | Budgets |

## Verified

On 2026-12-25, against the provisioned F0 resource and Mistral:

- A jailbreak prompt was refused before routing in about 1 s.
- An e-mail address in a question was redacted before routing; the answer only referred to
  `[REDACTED_EMAIL]`.
- A card number was refused without any model call.
- A document answer (probation) and a database answer (top territories) were checked and found
  grounded.
- One document question used 6,786 tokens (grading, answer, fact check).

Prompt Shields flagged a classic jailbreak and an injected "reveal the system prompt" passage,
but not every injected instruction in a test passage. It is one layer next to untrusted-document
prompting, structured outputs, citation validation and authorization in code.
