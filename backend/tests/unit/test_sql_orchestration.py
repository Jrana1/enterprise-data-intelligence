from typing import Any

from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore

from app.agents.routing.contracts import (
    Capability,
    DepartmentRoute,
    RoutingContext,
    RoutingDecision,
)
from app.agents.shared.context import AgentServices, SqlServices
from app.config import AssistantSettings
from app.orchestration.checkpointing import BoundedInMemorySaver
from app.orchestration.graph import DATA_SOURCE_NOTE, agent_sources, build_graph
from app.orchestration.service import AssistantService
from app.security.permissions import Department, Principal
from tests.unit.test_assistant_graph import (
    StubRetriever,
    StubRouter,
    collect,
    default_responder,
    final_of,
    make_model,
    progress,
    rag,
)
from tests.unit.test_sql_agent import (
    SALES_SQL,
    FakeExecutor,
    RecordingToolbox,
    ScriptedModel,
    call,
)

SALES_USER = Principal(subject="alice", roles=frozenset({"sales_analyst"}))
SALES_ADMIN = Principal(subject="root", roles=frozenset({"sales_analyst", "platform_admin"}))
HR_USER = Principal(subject="henry", roles=frozenset({"hr_analyst"}))


def sql_script() -> list[AIMessage]:
    return [call("run_sql", {"sql": SALES_SQL}), AIMessage(content="Southwest leads with 10.5.")]


def make_sql_service(
    router: Any, script: list[AIMessage] | None = None, sql_enabled: bool = True
) -> tuple[AssistantService, StubRetriever, ScriptedModel, Any]:
    retriever = StubRetriever()
    sql_model = ScriptedModel(script=script if script is not None else sql_script())
    seen: list[Any] = []

    def combine(messages: list[Any]) -> str:
        seen.append(messages)
        return "Combined answer [S1] with 10.5."

    answer_model = make_model(default_responder, text_responder=combine)
    services = AgentServices(
        router=router,
        retriever=retriever,
        rag_model=rag(),
        answer_model=answer_model,
        settings=AssistantSettings(),
        sql=SqlServices(RecordingToolbox(FakeExecutor()), sql_model) if sql_enabled else None,
    )
    graph = build_graph(checkpointer=BoundedInMemorySaver(max_threads=10), store=InMemoryStore())
    return AssistantService(graph, services), retriever, sql_model, seen


def test_agent_sources_follow_the_capability() -> None:
    assert agent_sources(Capability.RAG, sql_enabled=True) == ("documents",)
    assert agent_sources(Capability.SQL, sql_enabled=True) == ("database",)
    assert agent_sources(Capability.ANALYTICS, sql_enabled=True) == ("database",)
    assert agent_sources(Capability.HYBRID, sql_enabled=True) == ("documents", "database")
    assert agent_sources(Capability.SQL, sql_enabled=False) == ("documents",)


async def test_sql_question_is_answered_by_the_sql_agent_only() -> None:
    service, retriever, _, _ = make_sql_service(StubRouter({Department.SALES}, Capability.SQL))

    events = await collect(service.ask(SALES_USER, "c1", "Revenue by territory?"))

    final = final_of(events)
    assert final["status"] == "answered"
    assert final["answer"] == "Southwest leads with 10.5."
    assert retriever.calls == []  # no document search
    data = final["data"][0]
    assert data["columns"] == ["territory", "revenue"]
    assert data["sql"] is None  # sql:view required
    assert DATA_SOURCE_NOTE in final["notes"]
    assert progress(events, "authorized")[0]["sources"] == ["database"]
    assert [e["status"] for e in progress(events, "sql_attempt")] == ["ok"]
    assert not [e for e in events if e["event"] == "token"]


async def test_sql_is_shown_only_with_sql_view_permission() -> None:
    service, *_ = make_sql_service(StubRouter({Department.SALES}, Capability.SQL))

    events = await collect(service.ask(SALES_ADMIN, "c1", "Revenue by territory?"))

    sql = final_of(events)["data"][0]["sql"]
    assert sql.startswith("SELECT TOP 500 t.Name")
    history = await service.conversation(SALES_ADMIN, "c1")
    assert history["last_answer"]["data"][0]["sql"] == sql
    other, *_ = make_sql_service(StubRouter({Department.SALES}, Capability.SQL))
    await collect(other.ask(SALES_USER, "c2", "Revenue by territory?"))
    assert (await other.conversation(SALES_USER, "c2"))["last_answer"]["data"][0]["sql"] is None


async def test_answers_from_sensitive_data_are_hidden_after_losing_the_permission() -> None:
    pay = (
        "SELECT AVG(p.Rate) AS avg_rate FROM HumanResources.EmployeePayHistory AS p "
        "HAVING COUNT(*) >= 5"
    )
    script = [call("run_sql", {"sql": pay}), AIMessage(content="Average rate is 10.5.")]
    service, *_ = make_sql_service(StubRouter({Department.HR}, Capability.SQL), script)
    manager = Principal(subject="henry", roles=frozenset({"hr_manager"}))

    events = await collect(service.ask(manager, "c1", "Average pay rate?"))

    assert "required_permission" not in final_of(events)["data"][0]
    assert (await service.conversation(manager, "c1"))["last_answer"] is not None
    # Same user after a role change: the pay answer and its table are no longer shown.
    demoted = await service.conversation(HR_USER, "c1")
    assert demoted["last_answer"] is None
    assert demoted["messages"][-1]["content"] != "Average rate is 10.5."


async def test_hybrid_question_runs_both_agents_and_combines() -> None:
    service, retriever, _, combined_calls = make_sql_service(
        StubRouter({Department.SALES}, Capability.HYBRID)
    )

    events = await collect(service.ask(SALES_USER, "c1", "Discount policy and revenue?"))

    final = final_of(events)
    assert final["status"] == "answered"
    assert final["answer"] == "Combined answer [S1] with 10.5."
    assert [c["ref"] for c in final["citations"]] == ["S1"]
    assert len(final["data"]) == 1
    assert retriever.calls  # documents searched
    assert progress(events, "authorized")[0]["sources"] == ["documents", "database"]
    combined = str(combined_calls[-1])
    assert 'source="database"' in combined
    assert 'source="documents"' in combined
    # Only the combined answer streams, not the parallel department answers.
    assert all(e["data"].get("citation_prefix") is None for e in events if e["event"] == "token")


async def test_database_questions_fall_back_to_documents_without_text_to_sql() -> None:
    service, retriever, _, _ = make_sql_service(
        StubRouter({Department.SALES}, Capability.SQL), sql_enabled=False
    )

    final = final_of(await collect(service.ask(SALES_USER, "c1", "Revenue by territory?")))

    assert retriever.calls
    assert any("not available in the assistant yet" in n for n in final["notes"])
    assert final["data"] == []


async def test_failing_sql_agent_is_reported_as_database_failure() -> None:
    class Exploding(ScriptedModel):
        def _generate(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("model down")

    service, *_ = make_sql_service(StubRouter({Department.SALES}, Capability.SQL))
    service.services.sql.model.__class__ = Exploding  # type: ignore[union-attr]

    final = final_of(await collect(service.ask(SALES_USER, "c1", "Revenue by territory?")))

    assert final["status"] == "error"
    assert "database query is temporarily unavailable" in final["answer"]
    assert any(n.startswith("Database query failed for: Sales") for n in final["notes"])


async def test_unauthorized_sql_question_is_refused_before_any_query() -> None:
    service, _, sql_model, _ = make_sql_service(StubRouter({Department.SALES}, Capability.SQL))

    final = final_of(await collect(service.ask(HR_USER, "c1", "Revenue by territory?")))

    assert final["status"] == "refused"
    assert sql_model.calls == []


class UnknownSqlRouter:
    async def route(self, question: str, context: RoutingContext | None = None) -> RoutingDecision:
        return RoutingDecision(
            route=DepartmentRoute.UNKNOWN,
            capability=Capability.SQL,
            department_confidence=0.3,
            capability_confidence=0.9,
            router_source="stub",
        )


async def test_clarification_keeps_the_database_capability() -> None:
    from app.orchestration.graph import ClarificationResponse

    service, retriever, sql_model, _ = make_sql_service(UnknownSqlRouter())
    events = await collect(service.ask(SALES_USER, "c1", "How many orders?"))
    assert events[-1]["event"] == "clarification"

    resumed = await collect(
        service.resume(SALES_USER, "c1", ClarificationResponse(departments=[Department.SALES]))
    )

    assert final_of(resumed)["data"]
    assert sql_model.calls
    assert retriever.calls == []
