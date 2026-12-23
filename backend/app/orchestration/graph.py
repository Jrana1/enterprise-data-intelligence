"""Assistant orchestrator graph (LangGraph).

    START -> intake -+-> contextualize -+-> route -> authorize --Send--> {sales,hr,purchasing}_agent
                     +------------------+              |  |                        |
                                                       |  +-> clarify (interrupt)   v
                                                       +----> refuse -> END     synthesize -> END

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

from app.agents.hr.agent import build_agent as build_hr_agent
from app.agents.purchasing.agent import build_agent as build_purchasing_agent
from app.agents.routing.contracts import (
    Capability,
    DepartmentRoute,
    RoutingContext,
    RoutingDecision,
)
from app.agents.sales.agent import build_agent as build_sales_agent
from app.agents.shared.context import AgentContext
from app.agents.shared.llm import visible_text
from app.agents.shared.prompts import (
    CONTEXTUALIZE_SYSTEM,
    SYNTHESIZE_SYSTEM,
    StandaloneQuestion,
)
from app.agents.shared.rag_agent import TRANSIENT_RETRY, DepartmentAgentGraph, failed_result
from app.agents.shared.schemas import DEPARTMENT_NAMES, AgentStatus, Citation, DepartmentResult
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
FINAL_ANSWER_TAG = "final_answer"
PREFERENCES_NAMESPACE = "preferences"
DEPARTMENTS_KEY = "edi_departments"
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


def answer_message(text: str, departments: Sequence[Department]) -> AIMessage:
    """Assistant turn tagged with the departments whose documents it is based on."""
    return AIMessage(
        text, additional_kwargs={DEPARTMENTS_KEY: sorted(d.value for d in departments)}
    )


def is_visible(message: AnyMessage, principal: Principal) -> bool:
    """Earlier answers stay visible only while the user can still read all their departments."""
    if not isinstance(message, AIMessage):
        return True
    tagged = message.additional_kwargs.get(DEPARTMENTS_KEY, [])
    readable = {d.value for d in principal.departments}
    return all(value in readable for value in tagged)


# --- nodes ------------------------------------------------------------------------------------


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
    raw = await model.ainvoke(
        [
            SystemMessage(CONTEXTUALIZE_SYSTEM),
            HumanMessage(f"Conversation:\n{transcript}\n\nLatest message: {state['question']}"),
        ]
    )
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
    get_stream_writer()(
        {
            "type": "authorized",
            "departments": [d.value for d in ordered],
            "denied": [d.value for d in denied],
        }
    )
    question = state["standalone_question"]
    return Command(
        goto=[
            Send(
                AGENT_NODES[d],
                {
                    "department": d,
                    "question": question,
                    "other_departments": [o for o in ordered if o is not d],
                },
            )
            for d in ordered
        ],
        update={"authorized_departments": ordered, "denied_departments": denied},
    )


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
            capability=Capability.RAG,
            department_confidence=1.0,
            capability_confidence=1.0,
            router_source="user_clarification",
        )
        # Back through the gate: the user's choice is authorized like any router decision.
        return Command(goto="authorize", update={"routing": decision})
    if parsed.question:
        question = parsed.question.strip()
        return Command(
            goto="route",
            update={"standalone_question": question, "messages": [HumanMessage(question)]},
        )
    return Command(goto="refuse", update={"refusal_reason": RefusalReason.CLARIFICATION_UNRESOLVED})


@traced_node("refuse")
async def refuse(state: AssistantState) -> dict[str, Any]:
    """Fixed responses; no model is involved."""
    reason = state.get("refusal_reason") or RefusalReason.DEPARTMENT_ACCESS
    denied = ", ".join(DEPARTMENT_NAMES[d] for d in state.get("denied_departments", []))
    status = AnswerStatus.REFUSED
    if reason is RefusalReason.DEPARTMENT_ACCESS:
        text = f"You do not have access to {denied or 'the required'} documents."
    elif reason is RefusalReason.CROSS_DEPARTMENT:
        text = (
            "This question needs documents from several departments, which requires "
            "cross-department access. Ask about one department at a time."
        )
    elif reason is RefusalReason.NO_DEPARTMENT_ACCESS:
        text = "Your account has no access to any department documents."
    elif reason is RefusalReason.STEP_LIMIT:
        status = AnswerStatus.ERROR
        text = "This request took too many steps. Please ask a more specific question."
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
    results = sorted(state.get("department_results", []), key=lambda r: r.department)
    routing = state.get("routing")
    answered = [r for r in results if r.status is AgentStatus.ANSWERED]
    # Partial answers flagged insufficient_evidence still cite what they do state; their
    # citations were validated against the retrieved chunks, so they are kept.
    citations = {c.ref: c for r in results for c in r.citations}

    cited = [r for r in results if r.citations]
    if len(results) > 1 and cited:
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
    if status in {AnswerStatus.ANSWERED, AnswerStatus.PARTIAL} and not used:
        status = AnswerStatus.INSUFFICIENT_EVIDENCE
    final = FinalAnswer(
        status=status,
        answer=text,
        citations=used,
        departments=[r.department for r in results],
        notes=_notes(state, results, used, routing),
        router_source=routing.router_source if routing else None,
    )
    return {"final": final, "messages": [answer_message(text, [r.department for r in results])]}


async def _combine(results: list[DepartmentResult], runtime: Runtime[AgentContext]) -> str:
    sections = "\n\n".join(
        f'<specialist department="{DEPARTMENT_NAMES[r.department]}" status="{r.status.value}">\n'
        f"{r.answer}\n</specialist>"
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
        return "\n\n".join(f"### {DEPARTMENT_NAMES[r.department]}\n{r.answer}" for r in results)


def _notes(
    state: AssistantState,
    results: list[DepartmentResult],
    used: list[Citation],
    routing: RoutingDecision | None,
) -> list[str]:
    notes: list[str] = []
    denied = state.get("denied_departments", [])
    if denied:
        names = ", ".join(DEPARTMENT_NAMES[d] for d in denied)
        notes.append(f"{names} documents were not searched because you do not have access.")
    failed = [DEPARTMENT_NAMES[r.department] for r in results if r.status is AgentStatus.FAILED]
    if failed:
        notes.append(f"Document search failed for: {', '.join(failed)}.")
    if routing is not None and routing.capability in {
        Capability.SQL,
        Capability.ANALYTICS,
        Capability.HYBRID,
    }:
        notes.append(
            "Live database figures are not available in the assistant yet; this answer is "
            "based on documents only."
        )
    if any(c.synthetic for c in used):
        notes.append("Some sources are synthetic demonstration documents.")
    return notes


def department_error_handler(
    department: Department,
) -> Callable[..., Command[Literal["synthesize"]]]:
    """Turns a crashed department agent into a 'failed' result and still reaches synthesis.

    The handler runs as its own node, so it must route to synthesize explicitly; otherwise a run
    where every department fails would end without an answer.
    """

    def handler(state: Any, error: NodeError) -> Command[Literal["synthesize"]]:
        logger.error(
            "Department agent failed",
            extra={"department": department.value, "error": type(error.error).__name__},
        )
        return Command(
            goto="synthesize",
            update={"department_results": [failed_result(department, type(error.error).__name__)]},
        )

    handler.__name__ = f"{department.value.lower()}_error_handler"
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
    builder.add_node("intake", intake)
    builder.add_node("contextualize", contextualize, retry_policy=TRANSIENT_RETRY, timeout=60)
    # No node timeout: the router enforces its own budgets so its fallback policy still applies.
    builder.add_node("route", route)
    builder.add_node(
        "authorize", authorize, destinations=(*AGENT_NODES.values(), "clarify", "refuse")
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
    builder.add_node("synthesize", synthesize, defer=True, timeout=120)

    builder.add_edge(START, "intake")
    builder.add_conditional_edges("intake", has_history, ["contextualize", "route"])
    builder.add_edge("contextualize", "route")
    builder.add_edge("route", "authorize")
    builder.add_edge("refuse", END)
    builder.add_edge("synthesize", END)
    return builder.compile(checkpointer=checkpointer, store=store, name="edi_assistant")
