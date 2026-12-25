"""Runs the assistant graph for the API: conversation scoping, streaming and resume."""

import logging
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from app.agents.shared.context import AgentContext, AgentServices
from app.agents.shared.llm import visible_text
from app.agents.shared.rag_agent import DEPARTMENT_ANSWER_TAG
from app.agents.shared.schemas import CITATION_PREFIX
from app.guardrails.budget import BudgetGuard
from app.guardrails.input import QuestionCheck, check_question
from app.guardrails.output import MaskedStream
from app.guardrails.pii import PiiPolicy
from app.observability.langsmith import LangSmithTracing
from app.orchestration.graph import (
    FINAL_ANSWER_TAG,
    AssistantGraph,
    ClarificationResponse,
    is_visible,
    user_key,
)
from app.orchestration.state import AssistantInput, FinalAnswer
from app.security.permissions import Department, Permission, Principal

logger = logging.getLogger(__name__)

AssistantEvent = dict[str, Any]
REDACTED = "[Hidden: you no longer have access to the documents this answer was based on.]"


class NoPendingClarificationError(LookupError):
    """Resume was called but the conversation is not waiting for a clarification."""


class AssistantService:
    def __init__(
        self,
        graph: AssistantGraph,
        services: AgentServices,
        tracing: LangSmithTracing | None = None,
        budget: BudgetGuard | None = None,
    ) -> None:
        self.graph = graph
        self._services = services
        self._tracing = tracing
        self._budget = budget

    @property
    def services(self) -> AgentServices:
        return self._services

    def _config(self, principal: Principal, conversation_id: str) -> RunnableConfig:
        # The thread is derived from the authenticated subject, so one user can never load or
        # resume another user's conversation, whatever conversation ID they send.
        return {
            "configurable": {"thread_id": f"{user_key(principal.subject)}:{conversation_id}"},
            "recursion_limit": self._services.settings.recursion_limit,
        }

    def _run_config(
        self, principal: Principal, conversation_id: str, request_id: str | None
    ) -> RunnableConfig:
        config = self._config(principal, conversation_id)
        config["run_name"] = "edi_assistant"
        if self._tracing is not None:
            # Pseudonymous user key only; never the subject, name or e-mail.
            metadata = {
                "user_key": user_key(principal.subject),
                "conversation_id": conversation_id,
                "request_id": request_id or "",
            }
            config["callbacks"] = [self._tracing.tracer(metadata)]
            config["metadata"] = metadata
        return config

    def check_budget(self, principal: Principal) -> None:
        """Raises BudgetExceededError when the user's daily budget is used up."""
        if self._budget is not None:
            self._budget.check(user_key(principal.subject))

    def usage(self, principal: Principal) -> dict[str, Any] | None:
        return self._budget.status(user_key(principal.subject)) if self._budget else None

    def _context(self, principal: Principal, request_id: str | None) -> AgentContext:
        return AgentContext(principal=principal, services=self._services, request_id=request_id)

    async def ask(
        self,
        principal: Principal,
        conversation_id: str,
        question: str,
        *,
        dashboard_department: Department | None = None,
        request_id: str | None = None,
    ) -> AsyncIterator[AssistantEvent]:
        graph_input: AssistantInput = {
            "dashboard_department": dashboard_department,
            **_screened_input(await check_question(question.strip(), self._services.guardrails)),
        }
        async for event in self._run(graph_input, principal, conversation_id, request_id):
            yield event

    async def resume(
        self,
        principal: Principal,
        conversation_id: str,
        response: ClarificationResponse,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[AssistantEvent]:
        snapshot = await self.graph.aget_state(self._config(principal, conversation_id))
        if not snapshot.interrupts:
            raise NoPendingClarificationError(conversation_id)
        value: dict[str, Any] = response.model_dump(mode="json", exclude_none=True)
        if response.question:
            # Screened here: the resume value is stored as a pending write in the checkpoint.
            check = await check_question(response.question.strip(), self._services.guardrails)
            screened = _screened_input(check)
            value = {
                **value,
                **screened,
                "question": check.text or None,
            }
        command: Command[Any] = Command(resume=value)
        async for event in self._run(command, principal, conversation_id, request_id):
            yield event

    async def conversation(self, principal: Principal, conversation_id: str) -> dict[str, Any]:
        snapshot = await self.graph.aget_state(self._config(principal, conversation_id))
        messages = []
        for message in snapshot.values.get("messages", []):
            if not isinstance(message, HumanMessage | AIMessage):
                continue
            visible = is_visible(message, principal)
            messages.append(
                {
                    "role": "user" if isinstance(message, HumanMessage) else "assistant",
                    "content": visible_text(message.content) if visible else REDACTED,
                }
            )
        final = snapshot.values.get("final")
        last_answer = None
        if (
            isinstance(final, FinalAnswer)
            and set(final.departments) <= principal.departments
            and all(
                d.required_permission is None or d.required_permission in principal.permissions
                for d in final.data
            )
        ):
            last_answer = answer_payload(final, principal)
        return {
            "conversation_id": conversation_id,
            "messages": messages,
            "last_answer": last_answer,
            "pending_clarification": snapshot.interrupts[0].value if snapshot.interrupts else None,
        }

    async def _run(
        self,
        graph_input: AssistantInput | Command[Any],
        principal: Principal,
        conversation_id: str,
        request_id: str | None,
    ) -> AsyncIterator[AssistantEvent]:
        config = self._config(principal, conversation_id)
        guards = self._services.guardrails
        # In withhold mode no answer text may be shown before the groundedness verdict.
        withhold = guards.guard_model is not None and guards.groundedness_action == "withhold"
        stream = _TokenFilter(guards.output_pii, stream_tokens=not withhold)
        run_config = self._run_config(principal, conversation_id, request_id)
        budget = self._budget.question_budget(user_key(principal.subject)) if self._budget else None
        if budget is not None:
            existing = run_config.get("callbacks")
            run_config["callbacks"] = [*(existing if isinstance(existing, list) else []), budget]
        try:
            async for part in self.graph.astream(
                graph_input,
                run_config,
                context=self._context(principal, request_id),
                stream_mode=["custom", "messages", "updates"],
                subgraphs=True,
                version="v2",
            ):
                event = stream.to_event(part)
                if event is not None:
                    yield event
        finally:
            # Also when the client disconnects: the tokens were spent.
            if self._budget is not None and budget is not None:
                self._budget.record(user_key(principal.subject), budget)
        snapshot = await self.graph.aget_state(config)
        if snapshot.interrupts:
            yield {"event": "clarification", "data": snapshot.interrupts[0].value}
            return
        final = snapshot.values.get("final")
        if isinstance(final, FinalAnswer):
            yield {"event": "answer", "data": answer_payload(final, principal)}


def _screened_input(check: QuestionCheck) -> AssistantInput:
    """Graph input after the input guardrails: never the raw question."""
    return {
        "question": check.text,
        "screened": True,
        "input_block": check.blocked.value if check.blocked else None,
        "blocked_pii": list(check.blocked_types),
        "redacted_pii": list(check.redacted),
    }


def answer_payload(final: FinalAnswer, principal: Principal) -> dict[str, Any]:
    """The answer as sent to the client; the SQL only for holders of `sql:view`."""
    payload = final.model_dump(mode="json")
    for item in payload.get("data", []):
        item.pop("required_permission", None)
    if not principal.has(Permission.SQL_VIEW):
        for item in payload.get("data", []):
            item["sql"] = None
    return payload


class _TokenFilter:
    """Turns graph stream parts into API events and decides which model tokens are shown.

    Shown: the combined (multi-department) answer, and a department agent's answer when it is
    the only authorized department. Parallel department answers would interleave, so they are
    not streamed. Only visible text is forwarded, never model reasoning, and it is masked by the
    output PII policy before it is shown (the final answer event carries the masked full text).
    """

    def __init__(self, output_pii: PiiPolicy | None = None, *, stream_tokens: bool = True) -> None:
        self._single_department: Department | None = None
        self._stream_tokens = stream_tokens
        policy = output_pii or PiiPolicy({})
        self._streams = {"final": MaskedStream(policy), "department": MaskedStream(policy)}

    def to_event(self, part: Any) -> AssistantEvent | None:
        mode = part.get("type")
        data = part.get("data")
        if mode == "custom" and isinstance(data, dict):
            if data.get("type") == "authorized":
                departments = data.get("departments") or []
                sources = data.get("sources") or ["documents"]
                # Only a single document agent streams; with a database agent (or several
                # agents) the combined answer is streamed by synthesis instead.
                single = len(departments) == 1 and sources == ["documents"]
                self._single_department = Department(departments[0]) if single else None
            return {"event": "progress", "data": data}
        if mode != "messages" or not self._stream_tokens:
            return None
        message, metadata = data
        tags = metadata.get("tags") or []
        text = visible_text(getattr(message, "content", ""))
        if not text:
            return None
        if FINAL_ANSWER_TAG in tags:
            text = self._streams["final"].push(text)
            return {"event": "token", "data": {"text": text}} if text else None
        department = self._single_department
        if (
            department is not None
            and DEPARTMENT_ANSWER_TAG in tags
            and f"department:{department.value}" in tags
        ):
            # Department answers cite documents as [n]; the prefix lets the client show [H1].
            prefix = CITATION_PREFIX[department]
            text = self._streams["department"].push(text)
            if not text:
                return None
            return {"event": "token", "data": {"text": text, "citation_prefix": prefix}}
        return None
