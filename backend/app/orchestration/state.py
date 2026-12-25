"""Typed state of the assistant graph.

Persisted per conversation thread by the checkpointer. Service handles and the principal live in
the runtime context instead (never persisted, never writable by nodes).
"""

from enum import StrEnum
from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from langgraph.managed import RemainingSteps
from pydantic import BaseModel, ConfigDict, Field

from app.agents.routing.contracts import RoutingDecision
from app.agents.shared.schemas import Citation, DepartmentResult, SqlData
from app.security.permissions import Department


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CLARIFICATION = "clarification"
    REFUSED = "refused"
    ERROR = "error"


class RefusalReason(StrEnum):
    DEPARTMENT_ACCESS = "department_access"
    CROSS_DEPARTMENT = "cross_department"
    NO_DEPARTMENT_ACCESS = "no_department_access"
    CLARIFICATION_UNRESOLVED = "clarification_unresolved"
    STEP_LIMIT = "step_limit"
    # Input guardrails (app.guardrails.input.InputBlock).
    PERSONAL_DATA = "personal_data"
    PROMPT_ATTACK = "prompt_attack"
    SAFETY_UNAVAILABLE = "safety_unavailable"


class FinalAnswer(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: AnswerStatus
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    # Database results behind the answer (result tables, charts, SQL for sql:view holders).
    data: list[SqlData] = Field(default_factory=list)
    departments: list[Department] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    router_source: str | None = None
    # Groundedness check: True/False when checked, None when not checked or unavailable.
    grounded: bool | None = None


def reset_or_extend(
    left: list[DepartmentResult] | None, right: list[DepartmentResult] | None
) -> list[DepartmentResult]:
    """Parallel department agents append; writing None starts a new turn with an empty list."""
    if right is None:
        return []
    return [*(left or []), *right]


class AssistantInput(TypedDict, total=False):
    question: str
    dashboard_department: Department | None
    # Set by AssistantService, which runs the input guardrails before the graph so the raw
    # question never enters the graph, its checkpoints or traces: `question` is then the
    # checked text (empty when blocked). Without `screened` the input_guard node checks.
    screened: bool
    input_block: str | None
    blocked_pii: list[str]
    redacted_pii: list[str]


class AssistantOutput(TypedDict, total=False):
    final: FinalAnswer | None
    routing: RoutingDecision | None


class AssistantState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    question: str
    dashboard_department: Department | None
    standalone_question: str
    routing: RoutingDecision | None
    authorized_departments: list[Department]
    denied_departments: list[Department]
    refusal_reason: RefusalReason | None
    # Input guardrail verdict (see AssistantInput) and notes from the guardrails of this turn.
    screened: bool
    input_block: str | None
    blocked_pii: list[str]
    redacted_pii: list[str]
    guardrail_notes: list[str]
    department_results: Annotated[list[DepartmentResult], reset_or_extend]
    final: FinalAnswer | None
    remaining_steps: RemainingSteps
