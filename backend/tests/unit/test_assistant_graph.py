"""Graph-level tests with stubbed router, retriever and chat models (no network)."""

from collections.abc import Callable, Sequence
from typing import Any

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, PrivateAttr

from app.agents.routing.contracts import (
    Capability,
    DepartmentRoute,
    RoutingContext,
    RoutingDecision,
)
from app.agents.shared.context import AgentServices
from app.agents.shared.prompts import (
    RelevanceGrade,
    RewrittenQuery,
    StandaloneQuestion,
)
from app.config import AssistantSettings
from app.orchestration.checkpointing import BoundedInMemorySaver
from app.orchestration.graph import ClarificationResponse, build_graph, user_key
from app.orchestration.service import AssistantService, NoPendingClarificationError
from app.rag.models import Chunk, RetrievedChunk
from app.rag.retrieval.multi_query import QueryVariants
from app.security.permissions import Department, Permission, Principal

Responder = Callable[[type[BaseModel], list[BaseMessage]], BaseModel]
TextResponder = Callable[[list[BaseMessage]], str]


class FakeChatModel(BaseChatModel):
    """Plain calls return `text` (or `_text_responder(messages)`); structured calls are
    answered by `responder`."""

    text: str = "combined answer"
    blocks: list[dict[str, Any]] | None = None
    _responder: Responder | None = PrivateAttr(default=None)
    _text_responder: TextResponder | None = PrivateAttr(default=None)
    _calls: list[str] = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **_: Any) -> Any:
        self._calls.append("text")
        content: Any = self.blocks if self.blocks is not None else self.text
        if self._text_responder is not None:
            content = self._text_responder(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=content))])

    def with_structured_output(self, schema: Any, **_: Any) -> Any:  # type: ignore[override]
        async def respond(messages: list[BaseMessage]) -> BaseModel:
            self._calls.append(schema.__name__)
            assert self._responder is not None
            return self._responder(schema, messages)

        return RunnableLambda(lambda _: None, afunc=respond)

    @property
    def calls(self) -> list[str]:
        return self._calls


def make_model(
    responder: Responder | None = None,
    text: str = "combined answer",
    text_responder: TextResponder | None = None,
) -> FakeChatModel:
    model = FakeChatModel(text=text)
    model._responder = responder
    model._text_responder = text_responder
    return model


DEPARTMENT_ANSWER = "Answer from the policy [1]."


def rag(text: str = DEPARTMENT_ANSWER, **kwargs: Any) -> FakeChatModel:
    """RAG model: structured grading/rewriting plus a plain-text department answer."""
    return make_model(kwargs.pop("responder", default_responder), text=text, **kwargs)


class StubRouter:
    def __init__(self, departments: set[Department], capability: Capability = Capability.RAG):
        self.departments = frozenset(departments)
        self.capability = capability
        self.questions: list[str] = []

    async def route(self, question: str, context: RoutingContext | None = None) -> RoutingDecision:
        self.questions.append(question)
        if self.capability is Capability.CLARIFICATION:
            return RoutingDecision(
                route=DepartmentRoute.UNKNOWN,
                capability=Capability.CLARIFICATION,
                department_confidence=0.2,
                capability_confidence=0.2,
                router_source="stub",
            )
        route = (
            DepartmentRoute(next(iter(self.departments)).value)
            if len(self.departments) == 1
            else DepartmentRoute.MULTI_DEPARTMENT
        )
        return RoutingDecision(
            route=route,
            departments=self.departments,
            capability=self.capability,
            department_confidence=0.9,
            capability_confidence=0.9,
            router_source="stub",
        )


def chunk(department: Department, index: int, synthetic: bool = False) -> RetrievedChunk:
    permission = {
        Department.SALES: Permission.SALES_READ,
        Department.HR: Permission.HR_READ,
        Department.PURCHASING: Permission.PURCHASING_READ,
    }[department]
    return RetrievedChunk(
        chunk=Chunk(
            chunk_id=f"{department.value.lower()}-{index}",
            document_id=f"{department.value.lower()}-doc",
            chunk_index=index,
            title=f"{department.value} policy",
            content=f"{department.value} fact number {index}.",
            department=department,
            required_permission=permission,
            synthetic=synthetic,
        ),
        score=1.0 / (index + 1),
    )


class StubRetriever:
    def __init__(self, fail: set[Department] | None = None, empty_first: bool = False) -> None:
        self.calls: list[tuple[str, Department, str]] = []
        self.fail = fail or set()
        self.empty_first = empty_first

    async def retrieve(
        self, query: str, department: Department, principal: Principal, **_: Any
    ) -> Sequence[RetrievedChunk]:
        self.calls.append((query, department, principal.subject))
        if department in self.fail:
            raise RuntimeError("search exploded")
        if self.empty_first and len(self.calls) == 1:
            return []
        return [chunk(department, 0), chunk(department, 1)]


def default_responder(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
    if schema is RelevanceGrade:
        return RelevanceGrade(relevant_documents=[1], sufficient=True)
    if schema is RewrittenQuery:
        return RewrittenQuery(query="better query")
    if schema is StandaloneQuestion:
        return StandaloneQuestion(question="standalone follow-up question")
    if schema is QueryVariants:
        return QueryVariants(queries=[])  # multi-query has its own tests
    raise AssertionError(schema)


PRINCIPALS = {
    "hr": Principal(subject="henry", roles=frozenset({"hr_analyst"})),
    "sales": Principal(subject="alice", roles=frozenset({"sales_analyst"})),
    "two_no_cross": Principal(subject="tom", roles=frozenset({"sales_analyst", "hr_analyst"})),
    "exec": Principal(subject="erin", roles=frozenset({"executive"})),
    "nothing": Principal(subject="nobody", roles=frozenset({"knowledge_admin"})),
}


def make_service(
    router: StubRouter,
    retriever: StubRetriever | None = None,
    rag_model: FakeChatModel | None = None,
    answer_model: FakeChatModel | None = None,
    **settings: Any,
) -> tuple[AssistantService, StubRetriever, FakeChatModel, FakeChatModel]:
    retriever = retriever or StubRetriever()
    rag_model = rag_model or rag()
    answer_model = answer_model or make_model(default_responder)
    services = AgentServices(
        router=router,
        retriever=retriever,
        rag_model=rag_model,
        answer_model=answer_model,
        settings=AssistantSettings(**settings),
    )
    graph = build_graph(checkpointer=BoundedInMemorySaver(max_threads=50), store=InMemoryStore())
    return AssistantService(graph, services), retriever, rag_model, answer_model


async def collect(stream: Any) -> list[dict[str, Any]]:
    return [event async for event in stream]


def final_of(events: list[dict[str, Any]]) -> dict[str, Any]:
    answers: list[dict[str, Any]] = [e["data"] for e in events if e["event"] == "answer"]
    assert len(answers) == 1, events
    return answers[0]


def progress(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e["data"] for e in events if e["event"] == "progress" and e["data"]["type"] == kind]


# --- tests ------------------------------------------------------------------------------------


async def test_single_department_answer_with_validated_citations() -> None:
    service, retriever, _, answer_model = make_service(StubRouter({Department.HR}))

    events = await collect(service.ask(PRINCIPALS["hr"], "c1", "How much leave do I get?"))

    final = final_of(events)
    assert final["status"] == "answered"
    assert final["answer"] == "Answer from the policy [H1]."
    assert [c["chunk_id"] for c in final["citations"]] == ["hr-0"]
    assert final["router_source"] == "stub"
    assert retriever.calls == [("How much leave do I get?", Department.HR, "henry")]
    assert progress(events, "routing")[0]["departments"] == ["HR"]
    assert progress(events, "department_finished") == [
        {"type": "department_finished", "department": "HR", "status": "answered"}
    ]
    # A single department answer is returned as-is: no synthesis call.
    assert answer_model.calls == []


async def test_denied_department_never_reaches_retrieval_or_models() -> None:
    service, retriever, rag_model, answer_model = make_service(StubRouter({Department.HR}))

    final = final_of(await collect(service.ask(PRINCIPALS["sales"], "c1", "Salary bands?")))

    assert final["status"] == "refused"
    assert "Human Resources" in final["answer"]
    assert retriever.calls == []
    assert rag_model.calls == []
    assert answer_model.calls == []


async def test_partially_authorized_request_searches_only_readable_department() -> None:
    service, retriever, _, _ = make_service(StubRouter({Department.SALES, Department.HR}))

    final = final_of(await collect(service.ask(PRINCIPALS["sales"], "c1", "Discounts and pay?")))

    assert final["status"] == "answered"
    assert {call[1] for call in retriever.calls} == {Department.SALES}
    assert any("Human Resources data and documents were not used" in n for n in final["notes"])


async def test_multiple_departments_require_cross_department_permission() -> None:
    service, retriever, _, _ = make_service(StubRouter({Department.SALES, Department.HR}))

    final = final_of(
        await collect(service.ask(PRINCIPALS["two_no_cross"], "c1", "Compare pay and discounts"))
    )

    assert final["status"] == "refused"
    assert "cross-department" in final["answer"]
    assert retriever.calls == []


async def test_cross_department_runs_agents_in_parallel_and_synthesizes() -> None:
    answer_model = make_model(
        default_responder, text="Sales says [S1]. HR says [H1]. Made up [P9]."
    )
    service, retriever, _, _ = make_service(
        StubRouter({Department.SALES, Department.HR}), answer_model=answer_model
    )

    events = await collect(service.ask(PRINCIPALS["exec"], "c1", "Compare policies"))

    final = final_of(events)
    assert final["status"] == "answered"
    assert final["answer"] == "Sales says [S1]. HR says [H1]. Made up ."
    assert sorted(c["ref"] for c in final["citations"]) == ["H1", "S1"]
    assert {call[1] for call in retriever.calls} == {Department.SALES, Department.HR}
    assert answer_model.calls == ["text"]
    assert any(e["event"] == "token" for e in events)


async def test_insufficient_results_trigger_query_rewrite_and_second_retrieval() -> None:
    grades = iter([False, True])

    def responder(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        if schema is RelevanceGrade:
            return RelevanceGrade(relevant_documents=[1], sufficient=next(grades))
        return default_responder(schema, messages)

    service, retriever, rag_model, _ = make_service(
        StubRouter({Department.HR}), rag_model=rag(responder=responder)
    )

    events = await collect(service.ask(PRINCIPALS["hr"], "c1", "leave?"))

    assert final_of(events)["status"] == "answered"
    assert [call[0] for call in retriever.calls] == ["leave?", "better query"]
    assert rag_model.calls == [
        "QueryVariants",
        "RelevanceGrade",
        "RewrittenQuery",
        "RelevanceGrade",
        "text",
    ]
    assert [p["attempt"] for p in progress(events, "retrieval")] == [1, 2]


async def test_retrieval_attempts_are_bounded() -> None:
    def responder(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        if schema is RelevanceGrade:
            return RelevanceGrade(relevant_documents=[], sufficient=False)
        return default_responder(schema, messages)

    service, retriever, _, _ = make_service(
        StubRouter({Department.HR}), rag_model=rag(responder=responder), max_retrieval_attempts=3
    )

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "unknown topic")))

    assert final["status"] == "insufficient_evidence"
    assert final["citations"] == []
    assert len(retriever.calls) == 3


async def test_invented_citations_are_removed() -> None:
    service, _, _, _ = make_service(StubRouter({Department.HR}), rag_model=rag("Claim [7]."))

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "q")))

    assert final["status"] == "insufficient_evidence"
    assert final["answer"] == "Claim ."
    assert final["citations"] == []


async def test_failing_department_is_isolated_by_error_handler() -> None:
    service, _, _, _ = make_service(
        StubRouter({Department.SALES, Department.HR}),
        StubRetriever(fail={Department.SALES}),
        answer_model=make_model(default_responder, text="HR says [H1]."),
    )

    final = final_of(await collect(service.ask(PRINCIPALS["exec"], "c1", "Compare")))

    assert final["status"] == "partial"
    assert final["answer"] == "HR says [H1]."
    assert "Document search failed for: Sales." in final["notes"]


async def test_clarification_interrupt_and_resume_goes_back_through_the_gate() -> None:
    router = StubRouter(set(), Capability.CLARIFICATION)
    service, retriever, _, _ = make_service(router)
    principal = PRINCIPALS["two_no_cross"]

    events = await collect(service.ask(principal, "c1", "what about it?"))

    clarification = [e["data"] for e in events if e["event"] == "clarification"]
    assert [o["value"] for o in clarification[0]["options"]] == ["HR", "SALES"]
    assert not any(e["event"] == "answer" for e in events)
    assert (await service.conversation(principal, "c1"))["pending_clarification"] is not None

    final = final_of(
        await collect(
            service.resume(principal, "c1", ClarificationResponse(departments=[Department.HR]))
        )
    )
    assert final["status"] == "answered"
    assert final["router_source"] == "user_clarification"
    assert {call[1] for call in retriever.calls} == {Department.HR}

    # The chosen department is remembered (long-term store) and suggested next time.
    events = await collect(service.ask(principal, "c2", "and this?"))
    clarification = [e["data"] for e in events if e["event"] == "clarification"]
    assert clarification[0]["suggested"] == ["HR"]


async def test_clarification_choice_is_still_authorized() -> None:
    service, retriever, _, _ = make_service(StubRouter(set(), Capability.CLARIFICATION))
    principal = PRINCIPALS["sales"]
    await collect(service.ask(principal, "c1", "hmm"))

    final = final_of(
        await collect(
            service.resume(principal, "c1", ClarificationResponse(departments=[Department.HR]))
        )
    )

    assert final["status"] == "refused"
    assert retriever.calls == []


async def test_resume_without_pending_clarification_is_rejected() -> None:
    service, _, _, _ = make_service(StubRouter({Department.HR}))

    with pytest.raises(NoPendingClarificationError):
        await collect(service.resume(PRINCIPALS["hr"], "c1", ClarificationResponse(question="x")))


async def test_follow_up_questions_use_conversation_memory() -> None:
    router = StubRouter({Department.HR})
    service, _, _, answer_model = make_service(router)
    principal = PRINCIPALS["hr"]

    await collect(service.ask(principal, "c1", "How much leave do I get?"))
    await collect(service.ask(principal, "c1", "And for part-time staff?"))

    assert router.questions == ["How much leave do I get?", "standalone follow-up question"]
    assert answer_model.calls == ["StandaloneQuestion"]
    conversation = await service.conversation(principal, "c1")
    assert [m["role"] for m in conversation["messages"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]


async def test_conversations_are_isolated_per_user() -> None:
    service, _, _, _ = make_service(StubRouter({Department.HR}))
    await collect(service.ask(PRINCIPALS["hr"], "shared-id", "How much leave do I get?"))

    other = await service.conversation(PRINCIPALS["exec"], "shared-id")

    assert other["messages"] == []
    assert other["last_answer"] is None


async def test_document_only_note_for_database_questions() -> None:
    service, _, _, _ = make_service(StubRouter({Department.HR}, Capability.SQL))

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "How many employees?")))

    assert any("Live database figures are not available" in n for n in final["notes"])


# --- review regressions -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("departments", "principal"),
    [({Department.HR}, "hr"), ({Department.SALES, Department.HR}, "exec")],
)
async def test_all_departments_failing_still_produce_an_error_answer(
    departments: set[Department], principal: str
) -> None:
    service, _, _, _ = make_service(StubRouter(departments), StubRetriever(fail=departments))

    final = final_of(await collect(service.ask(PRINCIPALS[principal], "c1", "q")))

    assert final["status"] == "error"
    assert final["citations"] == []
    assert final["answer"]


async def test_checkpoints_contain_only_registered_types(caplog: pytest.LogCaptureFixture) -> None:
    service, _, _, _ = make_service(StubRouter({Department.SALES, Department.HR}))
    principal = PRINCIPALS["exec"]

    await collect(service.ask(principal, "c1", "Compare"))
    await collect(service.ask(principal, "c1", "And next year?"))
    await service.conversation(principal, "c1")

    assert "unregistered type" not in caplog.text


async def test_revoked_department_answers_are_hidden_and_not_reused() -> None:
    transcripts: list[str] = []

    def responder(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        if schema is StandaloneQuestion:
            transcripts.append(str(messages[-1].content))
        return default_responder(schema, messages)

    service, _, _, _ = make_service(StubRouter({Department.HR}), answer_model=make_model(responder))
    manager = Principal(subject="u1", roles=frozenset({"hr_manager"}))
    demoted = Principal(subject="u1", roles=frozenset({"sales_analyst"}))
    await collect(service.ask(manager, "c1", "Pay bands?"))

    history = await service.conversation(demoted, "c1")
    await collect(service.ask(demoted, "c1", "And for interns?"))

    assistant_messages = [m for m in history["messages"] if m["role"] == "assistant"]
    assert assistant_messages[0]["content"].startswith("[Hidden")
    assert history["last_answer"] is None
    assert "Answer from the policy" not in transcripts[0]
    assert "Pay bands?" in transcripts[0]


async def test_in_memory_conversations_are_bounded() -> None:
    saver = BoundedInMemorySaver(max_threads=2)
    services = AgentServices(
        router=StubRouter({Department.HR}),
        retriever=StubRetriever(),
        rag_model=rag(),
        answer_model=make_model(default_responder),
        settings=AssistantSettings(),
    )
    service = AssistantService(build_graph(checkpointer=saver, store=InMemoryStore()), services)
    principal = PRINCIPALS["hr"]

    for conversation in ("conv-a", "conv-b", "conv-c"):
        await collect(service.ask(principal, conversation, "Leave?"))

    assert saver.thread_count == 2
    assert (await service.conversation(principal, "conv-a"))["messages"] == []
    assert len((await service.conversation(principal, "conv-c"))["messages"]) == 2


def test_blank_clarification_question_is_rejected() -> None:
    with pytest.raises(ValueError, match="blank"):
        ClarificationResponse(question="   ")
    assert ClarificationResponse(question="  leave policy ").question == "leave policy"


async def test_reasoning_blocks_are_never_streamed_or_stored() -> None:
    answer_model = make_model(default_responder)
    answer_model.blocks = [
        {"type": "thinking", "thinking": [{"type": "text", "text": "SECRET REASONING"}]},
        {"type": "text", "text": "Sales says [S1]. HR says [H1]."},
    ]
    service, _, _, _ = make_service(
        StubRouter({Department.SALES, Department.HR}), answer_model=answer_model
    )
    principal = PRINCIPALS["exec"]

    events = await collect(service.ask(principal, "c1", "Compare"))
    conversation = await service.conversation(principal, "c1")

    assert final_of(events)["answer"] == "Sales says [S1]. HR says [H1]."
    assert "SECRET" not in str(events)
    assert "SECRET" not in str(conversation)
    assert [e["data"]["text"] for e in events if e["event"] == "token"] == [
        "Sales says [S1]. HR says [H1]."
    ]


class _FakeTracing:
    def __init__(self) -> None:
        self.metadata: list[dict[str, str]] = []

    def tracer(self, metadata: dict[str, str]) -> BaseCallbackHandler:
        self.metadata.append(metadata)
        return BaseCallbackHandler()


async def test_tracing_metadata_is_pseudonymous() -> None:
    service, _, _, _ = make_service(StubRouter({Department.HR}))
    tracing = _FakeTracing()
    service._tracing = tracing  # type: ignore[assignment]

    await collect(service.ask(PRINCIPALS["hr"], "c1", "Leave?", request_id="req-12345678"))

    assert tracing.metadata == [
        {"user_key": user_key("henry"), "conversation_id": "c1", "request_id": "req-12345678"}
    ]
    assert "henry" not in str(tracing.metadata)


async def test_answers_that_state_gaps_keep_their_valid_citations() -> None:
    model = rag("It is 1 to 9 months [1]; the country list is missing.")
    service, _, _, _ = make_service(StubRouter({Department.HR}), rag_model=model)

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "Probation?")))

    assert final["status"] == "answered"
    assert final["answer"] == "It is 1 to 9 months [H1]; the country list is missing."
    assert [c["chunk_id"] for c in final["citations"]] == ["hr-0"]


async def test_department_answer_without_citations_is_insufficient_evidence() -> None:
    model = rag("The documents do not cover this.")
    service, _, _, _ = make_service(StubRouter({Department.HR}), rag_model=model)

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "Pensions?")))

    assert final["status"] == "insufficient_evidence"
    assert final["citations"] == []


async def test_long_rewritten_query_is_clamped_instead_of_failing() -> None:
    grades = iter([False, True])

    def responder(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        if schema is RelevanceGrade:
            return RelevanceGrade(relevant_documents=[1], sufficient=next(grades))
        if schema is RewrittenQuery:
            return RewrittenQuery(query=" ".join(["probation"] * 80))
        return default_responder(schema, messages)

    service, retriever, _, _ = make_service(
        StubRouter({Department.HR}), rag_model=rag(responder=responder)
    )

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "probation?")))

    assert final["status"] == "answered"
    assert len(retriever.calls[1][0]) <= 300
    assert retriever.calls[1][0].startswith("probation probation")


async def test_invalid_relevance_grade_falls_back_to_top_results() -> None:
    def responder(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        if schema is RelevanceGrade:
            raise OutputParserException("not JSON")
        return default_responder(schema, messages)

    service, _, _, _ = make_service(StubRouter({Department.HR}), rag_model=rag(responder=responder))

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "leave?")))

    assert final["status"] == "answered"
    assert [c["chunk_id"] for c in final["citations"]] == ["hr-0"]


def _capture_answer_prompts(prompts: list[str]) -> TextResponder:
    def respond(messages: list[BaseMessage]) -> str:
        prompts.append(str(messages[-1].content))
        return DEPARTMENT_ANSWER

    return respond


async def test_multi_department_agents_are_scoped_to_their_part() -> None:
    prompts: list[str] = []
    model = rag(text_responder=_capture_answer_prompts(prompts))
    service, _, _, _ = make_service(StubRouter({Department.SALES, Department.HR}), rag_model=model)

    await collect(service.ask(PRINCIPALS["exec"], "c1", "Compare"))

    assert any("also involves Sales" in p and "Human Resources part" in p for p in prompts)
    assert any("also involves Human Resources" in p and "Sales part" in p for p in prompts)


async def test_single_department_prompt_is_not_scoped() -> None:
    prompts: list[str] = []
    model = rag(text_responder=_capture_answer_prompts(prompts))
    service, _, _, _ = make_service(StubRouter({Department.HR}), rag_model=model)

    await collect(service.ask(PRINCIPALS["hr"], "c1", "Leave?"))

    assert "Scope:" not in prompts[0]


async def test_multi_department_partial_evidence_is_still_combined() -> None:
    def respond(messages: list[BaseMessage]) -> str:
        sales = "Sales part" in str(messages[-1].content)
        return "Part [1]." if sales else "Nothing in the HR documents."

    answer_model = make_model(default_responder, text="Combined [S1] and [H1].")
    service, _, _, _ = make_service(
        StubRouter({Department.SALES, Department.HR}),
        rag_model=rag(text_responder=respond),
        answer_model=answer_model,
    )

    final = final_of(await collect(service.ask(PRINCIPALS["exec"], "c1", "Compare")))

    assert final["status"] == "partial"
    # [H1] is removed: the HR agent cited nothing.
    assert final["answer"] == "Combined [S1] and ."
    assert [c["ref"] for c in final["citations"]] == ["S1"]
    assert answer_model.calls == ["text"]


async def test_single_department_answer_is_streamed_with_citation_prefix() -> None:
    service, _, _, _ = make_service(StubRouter({Department.HR}))

    events = await collect(service.ask(PRINCIPALS["hr"], "c1", "Leave?"))

    tokens = [e["data"] for e in events if e["event"] == "token"]
    assert tokens == [{"text": DEPARTMENT_ANSWER, "citation_prefix": "H"}]
    assert final_of(events)["answer"] == "Answer from the policy [H1]."


async def test_parallel_department_answers_are_not_streamed_only_the_combined_one() -> None:
    answer_model = make_model(default_responder, text="Combined [S1] and [H1].")
    service, _, _, _ = make_service(
        StubRouter({Department.SALES, Department.HR}), answer_model=answer_model
    )

    events = await collect(service.ask(PRINCIPALS["exec"], "c1", "Compare"))

    tokens = [e["data"] for e in events if e["event"] == "token"]
    assert tokens == [{"text": "Combined [S1] and [H1]."}]


class _UncertainCapabilityRouter(StubRouter):
    async def route(self, question: str, context: RoutingContext | None = None) -> RoutingDecision:
        self.questions.append(question)
        department = next(iter(self.departments))
        return RoutingDecision(
            route=DepartmentRoute(department.value),
            departments=self.departments,
            capability=Capability.CLARIFICATION,
            department_confidence=0.98,
            capability_confidence=0.76,
            router_source="stub",
        )


async def test_known_department_with_uncertain_capability_is_authorized_not_clarified() -> None:
    service, retriever, _, _ = make_service(_UncertainCapabilityRouter({Department.SALES}))

    denied = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "Nike revenues?")))
    allowed = final_of(await collect(service.ask(PRINCIPALS["sales"], "c2", "Nike revenues?")))

    assert denied["status"] == "refused"
    assert "Sales" in denied["answer"]
    assert allowed["status"] == "answered"
    assert {call[1] for call in retriever.calls} == {Department.SALES}
