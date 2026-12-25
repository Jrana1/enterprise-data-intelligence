"""Assistant orchestrator graph (LangGraph).

    START -> input_guard -> intake -+-> contextualize -+-> route -> authorize --Send--> agents
              |                     +------------------+              |  |               |
              |                                 clarify (interrupt) <-+  |               v
              +--(blocked)---------------------------------------> refuse -> END  synthesize -> END

The input guard (PII policy, Prompt Shields) runs before any model, the router or the
conversation history sees the question; department agents screen retrieved passages.

LangGraph features used and why:
- typed state with reducers (messages via add_messages, parallel results with a resettable
  reducer) and input/output schemas;
- runtime context (principal + services) injected into nodes, never checkpointed;
- conditional edges and Command-based routing; the authorization gate is deterministic code;
- Send fan-out to department agents that are compiled subgraphs, run in parallel;
- node error handlers that route a failing department to synthesis as a 'failed' result;
- retry policies and timeouts on external calls (routing decisions are cached by the router,
  only when Jev answered, so outages are never cached);
- interrupt() for human-in-the-loop clarification, resumed with Command(resume=...);
- a checkpointer for multi-turn memory and a store for per-user preferences;
- custom stream events (progress) and message streaming of the synthesised answer;
- a deferred synthesis node that waits for all department branches.
"""

import hashlib
import logging
import re
from collections.abc import Callable, Sequence
from typing import Any, Literal

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.config import get_stream_writer
from langgraph.errors import NodeError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Checkpointer, Command, Send, interrupt
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.agents.hr.agent import PROFILE as HR_PROFILE
from app.agents.hr.agent import build_agent as build_hr_agent
from app.agents.purchasing.agent import PROFILE as PURCHASING_PROFILE
from app.agents.purchasing.agent import build_agent as build_purchasing_agent
from app.agents.routing.contracts import (
    Capability,
    DepartmentRoute,
    RoutingContext,
    RoutingDecision,
)
from app.agents.sales.agent import PROFILE as SALES_PROFILE
from app.agents.sales.agent import build_agent as build_sales_agent
from app.agents.shared.context import AgentContext
from app.agents.shared.llm import visible_text
from app.agents.shared.prompts import (
    CONTEXTUALIZE_SYSTEM,
    SYNTHESIZE_SYSTEM,
    StandaloneQuestion,
)
from app.agents.shared.rag_agent import (
    BUDGET_EXCEEDED,
    TRANSIENT_RETRY,
    DepartmentAgentGraph,
    failed_result,
)
from app.agents.shared.schemas import (
    DEPARTMENT_NAMES,
    AgentStatus,
    Citation,
    DepartmentResult,
    SqlData,
)
from app.agents.shared.sql_agent import SqlAgentGraph, build_sql_agent
from app.guardrails.budget import BudgetExceededError
from app.guardrails.input import InputBlock, QuestionCheck, check_question
from app.guardrails.output import check_groundedness, format_sources, mask_citation, mask_data
from app.guardrails.pii import describe as describe_pii
from app.observability.graph_tracing import traced_node
from app.orchestration.state import (
    AnswerStatus,
    AssistantInput,
    AssistantOutput,
    AssistantState,
    FinalAnswer,
    RefusalReason,
)
from app.security.permissions import Department, Permission, Principal

logger = logging.getLogger(__name__)

AGENT_NODES: dict[Department, str] = {
    Department.SALES: "sales_agent",
    Department.HR: "hr_agent",
    Department.PURCHASING: "purchasing_agent",
}
AGENT_BUILDERS: dict[Department, Callable[[], DepartmentAgentGraph]] = {
    Department.SALES: build_sales_agent,
    Department.HR: build_hr_agent,
    Department.PURCHASING: build_purchasing_agent,
}
SQL_AGENT_NODES: dict[Department, str] = {
    Department.SALES: "sales_sql_agent",
    Department.HR: "hr_sql_agent",
    Department.PURCHASING: "purchasing_sql_agent",
}
SQL_AGENT_BUILDERS: dict[Department, Callable[[], SqlAgentGraph]] = {
    Department.SALES: lambda: build_sql_agent(SALES_PROFILE),
    Department.HR: lambda: build_sql_agent(HR_PROFILE),
    Department.PURCHASING: lambda: build_sql_agent(PURCHASING_PROFILE),
}
# Capabilities answered from the database (HYBRID also searches documents).
DATABASE_CAPABILITIES = frozenset({Capability.SQL, Capability.ANALYTICS, Capability.HYBRID})
DATA_SOURCE_NOTE = (
    "Figures are computed from the Microsoft AdventureWorks sample database (data from 2011 to "
    "2014), not from live company systems."
)
FINAL_ANSWER_TAG = "final_answer"
PREFERENCES_NAMESPACE = "preferences"
DEPARTMENTS_KEY = "edi_departments"
PERMISSIONS_KEY = "edi_permissions"
_MARKER = re.compile(r"\[([SHP]\d{1,3})\]")
_MIN_REMAINING_STEPS = 6

AssistantGraph = CompiledStateGraph[AssistantState, AgentContext, AssistantInput, AssistantOutput]


class ClarificationResponse(BaseModel):
    """What the user sends to resume a clarification interrupt."""

    departments: list[Department] = Field(default_factory=list, max_length=3)
    question: str | None = Field(default=None, max_length=2000)

    @field_validator("question")
    @classmethod
    def _strip_question(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("question must not be blank")
        return stripped


def user_key(subject: str) -> str:
    return hashlib.sha256(subject.encode()).hexdigest()[:32]


def answer_message(
    text: str, departments: Sequence[Department], permissions: Sequence[Permission] = ()
) -> AIMessage:
    """Assistant turn tagged with its departments and the permissions its query results need."""
    tags: dict[str, Any] = {DEPARTMENTS_KEY: sorted(d.value for d in departments)}
    if permissions:
        tags[PERMISSIONS_KEY] = sorted({p.value for p in permissions})
    return AIMessage(text, additional_kwargs=tags)


def is_visible(message: AnyMessage, principal: Principal) -> bool:
    """Earlier answers stay visible only while the user still has their departments and the
    permissions their query results needed (e.g. pay data after a role change)."""
    if not isinstance(message, AIMessage):
        return True
    tagged = message.additional_kwargs.get(DEPARTMENTS_KEY, [])
    readable = {d.value for d in principal.departments}
    needed = message.additional_kwargs.get(PERMISSIONS_KEY, [])
    granted = {p.value for p in principal.permissions}
    return all(v in readable for v in tagged) and all(v in granted for v in needed)


# --- nodes ------------------------------------------------------------------------------------

WITHHELD_QUESTION = "[Question withheld by the safety check]"
_BLOCK_REASONS: dict[InputBlock, RefusalReason] = {
    InputBlock.PERSONAL_DATA: RefusalReason.PERSONAL_DATA,
    InputBlock.PROMPT_ATTACK: RefusalReason.PROMPT_ATTACK,
    InputBlock.SAFETY_UNAVAILABLE: RefusalReason.SAFETY_UNAVAILABLE,
}


def _new_turn() -> dict[str, Any]:
    return {
        "routing": None,
        "authorized_departments": [],
        "denied_departments": [],
        "refusal_reason": None,
        "blocked_pii": [],
        "guardrail_notes": [],
        "department_results": None,
        "final": None,
    }


def _blocked(check: QuestionCheck, stage: str) -> dict[str, Any]:
    """State update for a blocked question: the text itself is never stored."""
    get_stream_writer()({"type": "guardrail", "stage": stage, "action": "blocked"})
    reason = _BLOCK_REASONS[check.blocked] if check.blocked else RefusalReason.PROMPT_ATTACK
    return {
        "messages": [HumanMessage(WITHHELD_QUESTION)],
        "refusal_reason": reason,
        "blocked_pii": list(check.blocked_types),
    }


def _redaction_note(check: QuestionCheck, stage: str) -> list[str]:
    if not check.redacted:
        return []
    get_stream_writer()(
        {"type": "guardrail", "stage": stage, "action": "redacted", "types": list(check.redacted)}
    )
    text = describe_pii(check.redacted)
    return [f"{text[0].upper()}{text[1:]} was removed from your question before it was processed."]


@traced_node("input_guard")
async def input_guard(
    state: AssistantState, runtime: Runtime[AgentContext]
) -> Command[Literal["intake", "refuse"]]:
    """PII and Prompt Shields before the question reaches any model, the router or history.

    AssistantService screens questions before the graph (``screened``); direct graph callers
    (evaluation) are checked here.
    """
    if state.get("screened"):
        block = state.get("input_block")
        check = QuestionCheck(
            text=state.get("question", ""),
            redacted=tuple(state.get("redacted_pii", [])),
            blocked=InputBlock(block) if block else None,
            blocked_types=tuple(state.get("blocked_pii", [])),
        )
    else:
        question = state.get("question", "").strip()
        check = await check_question(question, runtime.context.services.guardrails)
    # The verdict is per turn: the next direct invocation must be checked again.
    reset: dict[str, Any] = {"screened": False, "input_block": None, "redacted_pii": []}
    if check.blocked is not None:
        return Command(
            goto="refuse",
            update={**_new_turn(), **reset, **_blocked(check, "input"), "question": ""},
        )
    return Command(
        goto="intake",
        update={
            **reset,
            "question": check.text,
            "guardrail_notes": _redaction_note(check, "input"),
        },
    )


@traced_node("intake")
async def intake(state: AssistantState) -> dict[str, Any]:
    question = state.get("question", "").strip()
    return {
        "messages": [HumanMessage(question)],
        "standalone_question": question,
        "routing": None,
        "authorized_departments": [],
        "denied_departments": [],
        "refusal_reason": None,
        "blocked_pii": [],
        "department_results": None,
        "final": None,
    }


def has_history(state: AssistantState) -> Literal["contextualize", "route"]:
    return "contextualize" if len(state.get("messages", [])) > 1 else "route"


@traced_node("contextualize")
async def contextualize(state: AssistantState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    services = runtime.context.services
    turns = services.settings.history_turns * 2
    principal = runtime.context.principal
    # Answers from departments the user can no longer read never flow into new prompts.
    history = [m for m in state["messages"][:-1] if is_visible(m, principal)]
    history = history[-turns:] if turns else []
    if not history:
        return {"standalone_question": state["standalone_question"]}
    transcript = "\n".join(f"{_role(m)}: {_text(m)[:1500]}" for m in history)
    model = services.answer_model.with_structured_output(StandaloneQuestion)
    try:
        raw = await model.ainvoke(
            [
                SystemMessage(CONTEXTUALIZE_SYSTEM),
                HumanMessage(f"Conversation:\n{transcript}\n\nLatest message: {state['question']}"),
            ]
        )
    except BudgetExceededError:
        # No tokens left: the question as asked; departments then report the budget stop.
        return {"standalone_question": state["standalone_question"]}
    result = raw if isinstance(raw, StandaloneQuestion) else StandaloneQuestion.model_validate(raw)
    return {"standalone_question": result.question.strip()}


@traced_node("route")
async def route(state: AssistantState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    context = RoutingContext(dashboard_department=state.get("dashboard_department"))
    decision = await runtime.context.services.router.route(state["standalone_question"], context)
    get_stream_writer()(
        {
            "type": "routing",
            "departments": sorted(d.value for d in decision.departments),
            "capability": decision.capability.value,
            "router_source": decision.router_source,
            "department_confidence": decision.department_confidence,
            "capability_confidence": decision.capability_confidence,
        }
    )
    return {"routing": decision}


@traced_node("authorize")
async def authorize(state: AssistantState, runtime: Runtime[AgentContext]) -> Command[Any]:
    """Deterministic authorization gate. Denied requests never reach an agent or a model."""
    decision = state.get("routing")
    if state.get("remaining_steps", _MIN_REMAINING_STEPS) < _MIN_REMAINING_STEPS:
        return Command(goto="refuse", update={"refusal_reason": RefusalReason.STEP_LIMIT})
    # Clarify only when no department could be identified: the clarification asks for
    # departments, and with documents as the only capability an uncertain capability does not
    # change what is dispatched. Known departments are authorized first (deny before asking).
    if decision is None or not decision.departments:
        return Command(goto="clarify")
    principal = runtime.context.principal
    requested = decision.departments
    authorized = requested & principal.departments
    denied = sorted(requested - authorized)
    if not authorized:
        return Command(
            goto="refuse",
            update={
                "denied_departments": denied,
                "refusal_reason": RefusalReason.DEPARTMENT_ACCESS,
            },
        )
    if len(authorized) > 1 and not principal.has(Permission.CROSS_DEPARTMENT):
        return Command(
            goto="refuse",
            update={
                "denied_departments": denied,
                "refusal_reason": RefusalReason.CROSS_DEPARTMENT,
            },
        )
    ordered = sorted(authorized)
    sources = agent_sources(
        decision.capability, sql_enabled=runtime.context.services.sql is not None
    )
    get_stream_writer()(
        {
            "type": "authorized",
            "departments": [d.value for d in ordered],
            "denied": [d.value for d in denied],
            "sources": list(sources),
        }
    )
    question = state["standalone_question"]
    nodes = {"documents": AGENT_NODES, "database": SQL_AGENT_NODES}
    return Command(
        goto=[
            Send(
                nodes[source][d],
                {
                    "department": d,
                    "question": question,
                    "other_departments": [o for o in ordered if o is not d],
                    "sources": list(sources),
                },
            )
            for d in ordered
            for source in sources
        ],
        update={"authorized_departments": ordered, "denied_departments": denied},
    )


def agent_sources(capability: Capability, *, sql_enabled: bool) -> tuple[str, ...]:
    """Which agents answer: documents (RAG), database (Text-to-SQL) or both (HYBRID)."""
    if not sql_enabled or capability not in DATABASE_CAPABILITIES:
        return ("documents",)
    if capability is Capability.HYBRID:
        return ("documents", "database")
    return ("database",)


@traced_node("clarify")
async def clarify(state: AssistantState, runtime: Runtime[AgentContext]) -> Command[Any]:
    """Human-in-the-loop: pause the run and ask which department or what exactly is meant."""
    principal = runtime.context.principal
    options = sorted(principal.departments)
    if not options:
        return Command(goto="refuse", update={"refusal_reason": RefusalReason.NO_DEPARTMENT_ACCESS})
    suggested = await _preferred_departments(runtime.store, principal.subject, options)
    response = interrupt(
        {
            "type": "clarification",
            "message": (
                "I am not sure which department's documents answer this. Choose one or more "
                "departments, or rephrase the question."
            ),
            "options": [{"value": d.value, "label": DEPARTMENT_NAMES[d]} for d in options],
            "suggested": [d.value for d in suggested],
        }
    )
    screened = isinstance(response, dict) and bool(response.get("screened"))
    if screened and response.get("input_block"):
        blocked = QuestionCheck(
            text="",
            blocked=InputBlock(response["input_block"]),
            blocked_types=tuple(response.get("blocked_pii") or ()),
        )
        return Command(goto="refuse", update=_blocked(blocked, "clarification"))
    try:
        parsed = ClarificationResponse.model_validate(response)
    except ValidationError:
        parsed = ClarificationResponse()
    if parsed.departments:
        chosen = frozenset(parsed.departments)
        await _remember_departments(runtime.store, principal.subject, chosen)
        decision = RoutingDecision(
            route=(
                DepartmentRoute(next(iter(chosen)).value)
                if len(chosen) == 1
                else DepartmentRoute.MULTI_DEPARTMENT
            ),
            departments=chosen,
            capability=_clarified_capability(state.get("routing")),
            department_confidence=1.0,
            capability_confidence=1.0,
            router_source="user_clarification",
        )
        # Back through the gate: the user's choice is authorized like any router decision.
        return Command(goto="authorize", update={"routing": decision})
    if parsed.question:
        if screened:
            check = QuestionCheck(
                text=parsed.question.strip(),
                redacted=tuple(response.get("redacted_pii") or ()),
            )
        else:
            check = await check_question(
                parsed.question.strip(), runtime.context.services.guardrails
            )
        if check.blocked is not None:
            return Command(goto="refuse", update=_blocked(check, "clarification"))
        notes = [*state.get("guardrail_notes", []), *_redaction_note(check, "clarification")]
        return Command(
            goto="route",
            update={
                "standalone_question": check.text,
                "messages": [HumanMessage(check.text)],
                "guardrail_notes": notes,
            },
        )
    return Command(goto="refuse", update={"refusal_reason": RefusalReason.CLARIFICATION_UNRESOLVED})


def _clarified_capability(decision: RoutingDecision | None) -> Capability:
    """Keeps a database capability across the clarification; otherwise documents."""
    if decision is not None and decision.capability in DATABASE_CAPABILITIES:
        return decision.capability
    return Capability.RAG


@traced_node("refuse")
async def refuse(state: AssistantState) -> dict[str, Any]:
    """Fixed responses; no model is involved."""
    reason = state.get("refusal_reason") or RefusalReason.DEPARTMENT_ACCESS
    denied = ", ".join(DEPARTMENT_NAMES[d] for d in state.get("denied_departments", []))
    status = AnswerStatus.REFUSED
    if reason is RefusalReason.DEPARTMENT_ACCESS:
        text = f"You do not have access to {denied or 'the required'} data or documents."
    elif reason is RefusalReason.CROSS_DEPARTMENT:
        text = (
            "This question needs data or documents from several departments, which requires "
            "cross-department access. Ask about one department at a time."
        )
    elif reason is RefusalReason.NO_DEPARTMENT_ACCESS:
        text = "Your account has no access to any department documents."
    elif reason is RefusalReason.STEP_LIMIT:
        status = AnswerStatus.ERROR
        text = "This request took too many steps. Please ask a more specific question."
    elif reason is RefusalReason.PERSONAL_DATA:
        found = describe_pii(state.get("blocked_pii", [])) or "personal data"
        text = (
            f"Your question contains {found}. Remove it and ask again; the assistant does not "
            "need such identifiers to answer."
        )
    elif reason is RefusalReason.PROMPT_ATTACK:
        text = (
            "This request was blocked by the safety check because it tries to change the "
            "assistant's rules. Ask a question about company documents or data instead."
        )
    elif reason is RefusalReason.SAFETY_UNAVAILABLE:
        status = AnswerStatus.ERROR
        text = "The safety check is temporarily unavailable. Please try again in a moment."
    else:
        status = AnswerStatus.CLARIFICATION
        text = "Please ask again with more detail, for example the policy or report you mean."
    routing = state.get("routing")
    final = FinalAnswer(
        status=status, answer=text, router_source=routing.router_source if routing else None
    )
    return {"final": final, "messages": [answer_message(text, [])]}


@traced_node("synthesize")
async def synthesize(state: AssistantState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    results = sorted(state.get("department_results", []), key=lambda r: (r.department, r.source))
    routing = state.get("routing")
    answered = [r for r in results if r.status is AgentStatus.ANSWERED]
    # Partial answers flagged insufficient_evidence still cite what they do state; their
    # citations were validated against the retrieved chunks, so they are kept.
    citations = {c.ref: c for r in results for c in r.citations}
    # Database results are evidence like citations (figures from executed queries); they are
    # shown even when the agent could not write an answer for them.
    data = [d for r in results if r.status is not AgentStatus.FAILED for d in r.data]

    with_evidence = [r for r in results if r.citations or r.data]
    if len(results) > 1 and with_evidence:
        all_answered = len(answered) == len(results)
        status = AnswerStatus.ANSWERED if all_answered else AnswerStatus.PARTIAL
        text = await _combine(results, runtime)
    elif not answered:
        failed = all(r.status is AgentStatus.FAILED for r in results)
        status = AnswerStatus.ERROR if failed else AnswerStatus.INSUFFICIENT_EVIDENCE
        text = "\n\n".join(r.answer for r in results) or "No department could answer this."
    else:
        status = AnswerStatus.ANSWERED
        text = answered[0].answer

    text = _MARKER.sub(lambda m: m.group(0) if m.group(1) in citations else "", text).strip()
    used = [citations[ref] for ref in dict.fromkeys(_MARKER.findall(text)) if ref in citations]
    if status in {AnswerStatus.ANSWERED, AnswerStatus.PARTIAL} and not used and not data:
        status = AnswerStatus.INSUFFICIENT_EVIDENCE
    departments = list(dict.fromkeys(r.department for r in results))
    final = FinalAnswer(
        status=status,
        answer=text,
        citations=used,
        data=data,
        departments=departments,
        notes=_notes(state, results, used, routing, data, runtime),
        router_source=routing.router_source if routing else None,
    )
    # The answer is stored in the history by the output guard, after masking.
    return {"final": final}


WITHHELD_ANSWER = (
    "An answer was drafted, but the automatic fact check could not confirm it against the "
    "sources, so it is not shown. Try rephrasing the question or ask about a specific document."
)


@traced_node("output_guard")
async def output_guard(state: AssistantState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
    """Groundedness check against the cited sources, then PII masking, then the history.

    Also drops the department results (with full passage text) from the conversation state.
    """
    final = state.get("final")
    if final is None:
        return {"department_results": None}
    guards = runtime.context.services.guardrails
    writer = get_stream_writer()
    update: dict[str, Any] = {}
    notes = list(final.notes)
    checkable = final.status in {AnswerStatus.ANSWERED, AnswerStatus.PARTIAL} and bool(
        final.citations or final.data
    )
    if guards.guard_model is not None and checkable:
        sources = format_sources(
            final.citations,
            runtime.context.evidence,
            final.data,
            max_chars=guards.groundedness_max_source_chars,
        )
        try:
            verdict = await check_groundedness(
                guards.guard_model, state.get("standalone_question", ""), final.answer, sources
            )
        except Exception as exc:
            logger.warning("Groundedness check failed", extra={"error": type(exc).__name__})
            if guards.groundedness_action == "withhold":
                # Fail closed: an unchecked answer is not shown in withhold mode.
                update |= {
                    "status": AnswerStatus.INSUFFICIENT_EVIDENCE,
                    "answer": WITHHELD_ANSWER,
                    "citations": [],
                }
            else:
                notes.append("The automatic fact check was not available for this answer.")
        else:
            update["grounded"] = verdict.grounded
            writer(
                {
                    "type": "guardrail",
                    "stage": "output",
                    "action": "checked",
                    "grounded": verdict.grounded,
                }
            )
            if not verdict.grounded and guards.groundedness_action == "withhold":
                update |= {
                    "status": AnswerStatus.INSUFFICIENT_EVIDENCE,
                    "answer": WITHHELD_ANSWER,
                    "citations": [],
                }
            elif not verdict.grounded:
                claims = "; ".join(
                    f'"{c.strip()}"' for c in verdict.unsupported_claims if c.strip()
                )
                notes.append(
                    "Automatic fact check: some statements could not be verified in the sources"
                    + (f" ({claims})" if claims else "")
                    + ". Check them against the sources before relying on them."
                )

    policy = guards.output_pii
    answer = policy.apply(update.get("answer", final.answer))
    masked_notes = [policy.apply(n).text for n in notes]
    citations = [mask_citation(c, policy) for c in update.get("citations", final.citations)]
    data = [mask_data(d, policy) for d in final.data]
    if answer.found or citations != final.citations or data != final.data:
        writer(
            {
                "type": "guardrail",
                "stage": "output",
                "action": "masked",
                "types": list(answer.found),
            }
        )
    guarded = final.model_copy(
        update={
            **update,
            "answer": answer.text,
            "notes": masked_notes,
            "citations": citations,
            "data": data,
        }
    )
    permissions = [d.required_permission for d in data if d.required_permission is not None]
    return {
        "final": guarded,
        "messages": [answer_message(guarded.answer, guarded.departments, permissions)],
        "department_results": None,
    }


async def _combine(results: list[DepartmentResult], runtime: Runtime[AgentContext]) -> str:
    sections = "\n\n".join(
        f'<specialist department="{DEPARTMENT_NAMES[r.department]}" source="{r.source}" '
        f'status="{r.status.value}">\n{r.answer}\n</specialist>'
        for r in results
    )
    model = runtime.context.services.answer_model.with_config(tags=[FINAL_ANSWER_TAG])
    try:
        message = await model.ainvoke(
            [SystemMessage(SYNTHESIZE_SYSTEM), HumanMessage(f"Specialist answers:\n{sections}")]
        )
        return _text(message)
    except Exception as exc:  # explicit, visible fallback: show the specialist answers as-is
        logger.warning("Answer synthesis failed", extra={"error": type(exc).__name__})
        return "\n\n".join(
            f"### {DEPARTMENT_NAMES[r.department]} ({r.source})\n{r.answer}" for r in results
        )


def _notes(
    state: AssistantState,
    results: list[DepartmentResult],
    used: list[Citation],
    routing: RoutingDecision | None,
    data: list[SqlData],
    runtime: Runtime[AgentContext],
) -> list[str]:
    notes: list[str] = list(state.get("guardrail_notes", []))
    denied = state.get("denied_departments", [])
    if denied:
        names = ", ".join(DEPARTMENT_NAMES[d] for d in denied)
        notes.append(f"{names} data and documents were not used because you do not have access.")
    for source, label in (("documents", "Document search"), ("database", "Database query")):
        failed = [
            DEPARTMENT_NAMES[r.department]
            for r in results
            if r.status is AgentStatus.FAILED
            and r.source == source
            and r.error_code != BUDGET_EXCEEDED
        ]
        if failed:
            notes.append(f"{label} failed for: {', '.join(failed)}.")
    if (
        routing is not None
        and routing.capability in DATABASE_CAPABILITIES
        and runtime.context.services.sql is None
    ):
        notes.append(
            "Live database figures are not available in the assistant yet; this answer is "
            "based on documents only."
        )
    if any(r.error_code == BUDGET_EXCEEDED for r in results):
        notes.append(
            "The token budget for this question was reached, so the answer may be incomplete."
        )
    if data:
        notes.append(DATA_SOURCE_NOTE)
    withheld = sum(r.withheld_passages for r in results)
    if withheld:
        notes.append(
            f"{withheld} document passage{'s were' if withheld > 1 else ' was'} not used because "
            "it contained instructions aimed at the assistant (Prompt Shields)."
        )
    if any(c.synthetic for c in used):
        notes.append("Some sources are synthetic demonstration documents.")
    return notes


def department_error_handler(
    department: Department, *, database: bool = False
) -> Callable[..., Command[Literal["synthesize"]]]:
    """Turns a crashed department agent into a 'failed' result and still reaches synthesis.

    The handler runs as its own node, so it must route to synthesize explicitly; otherwise a run
    where every department fails would end without an answer.
    """

    def handler(state: Any, error: NodeError) -> Command[Literal["synthesize"]]:
        logger.error(
            "Department agent failed",
            extra={
                "department": department.value,
                "database": database,
                "error": type(error.error).__name__,
            },
        )
        code = (
            BUDGET_EXCEEDED
            if isinstance(error.error, BudgetExceededError)
            else type(error.error).__name__
        )
        result = failed_result(department, code, database=database)
        return Command(goto="synthesize", update={"department_results": [result]})

    kind = "sql_" if database else ""
    handler.__name__ = f"{department.value.lower()}_{kind}error_handler"
    return handler


# --- helpers ----------------------------------------------------------------------------------


async def _preferred_departments(
    store: BaseStore | None, subject: str, options: list[Department]
) -> list[Department]:
    if store is None:
        return []
    item = await store.aget((PREFERENCES_NAMESPACE, user_key(subject)), "departments")
    if item is None:
        return []
    saved = item.value.get("departments", [])
    return [d for d in options if d.value in saved]


async def _remember_departments(
    store: BaseStore | None, subject: str, departments: frozenset[Department]
) -> None:
    if store is not None:
        await store.aput(
            (PREFERENCES_NAMESPACE, user_key(subject)),
            "departments",
            {"departments": sorted(d.value for d in departments)},
        )


def _role(message: AnyMessage) -> str:
    return "User" if isinstance(message, HumanMessage) else "Assistant"


def _text(message: Any) -> str:
    return visible_text(getattr(message, "content", message))


# --- graph ------------------------------------------------------------------------------------


def build_graph(
    *,
    checkpointer: Checkpointer = None,
    store: BaseStore | None = None,
) -> AssistantGraph:
    builder = StateGraph(
        AssistantState,
        context_schema=AgentContext,
        input_schema=AssistantInput,
        output_schema=AssistantOutput,
    )
    builder.add_node("input_guard", input_guard, destinations=("intake", "refuse"), timeout=60)
    builder.add_node("intake", intake)
    builder.add_node("contextualize", contextualize, retry_policy=TRANSIENT_RETRY, timeout=60)
    # No node timeout: the router enforces its own budgets so its fallback policy still applies.
    builder.add_node("route", route)
    builder.add_node(
        "authorize",
        authorize,
        destinations=(*AGENT_NODES.values(), *SQL_AGENT_NODES.values(), "clarify", "refuse"),
    )
    builder.add_node("clarify", clarify, destinations=("authorize", "route", "refuse"))
    builder.add_node("refuse", refuse)
    for department, node in AGENT_NODES.items():
        builder.add_node(
            node,
            AGENT_BUILDERS[department](),
            error_handler=department_error_handler(department),
            metadata={"department": department.value},
        )
        builder.add_edge(node, "synthesize")
    for department, node in SQL_AGENT_NODES.items():
        builder.add_node(
            node,
            SQL_AGENT_BUILDERS[department](),
            error_handler=department_error_handler(department, database=True),
            metadata={"department": department.value, "capability": "SQL"},
        )
        builder.add_edge(node, "synthesize")
    builder.add_node("synthesize", synthesize, defer=True, timeout=120)
    builder.add_node("output_guard", output_guard, timeout=120)

    builder.add_edge(START, "input_guard")
    builder.add_conditional_edges("intake", has_history, ["contextualize", "route"])
    builder.add_edge("contextualize", "route")
    builder.add_edge("route", "authorize")
    builder.add_edge("refuse", END)
    builder.add_edge("synthesize", "output_guard")
    builder.add_edge("output_guard", END)
    return builder.compile(checkpointer=checkpointer, store=store, name="edi_assistant")
