import datetime as dt
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr
from sqlalchemy.sql.elements import TextClause

from app.agents.hr.agent import PROFILE as HR_PROFILE
from app.agents.sales.agent import PROFILE as SALES_PROFILE
from app.agents.shared.context import AgentContext, AgentServices, SqlServices
from app.agents.shared.prompts import DepartmentProfile
from app.agents.shared.sql_agent import build_sql_agent
from app.config import AssistantSettings, DatabaseSettings, TextToSqlSettings
from app.database.executor import QueryExecutionError, QueryResult
from app.security.permissions import Department, Permission, Principal
from app.text_to_sql.catalog import default_catalogs
from app.text_to_sql.toolbox import LeastPrivilegeError, SqlToolbox, SqlToolError, to_json_value

SALES_SQL = (
    "SELECT t.Name AS territory, SUM(h.SubTotal) AS revenue FROM Sales.SalesOrderHeader AS h "
    "JOIN Sales.SalesTerritory AS t ON t.TerritoryID = h.TerritoryID GROUP BY t.Name"
)
SALES = Principal(subject="alice", roles=frozenset({"sales_analyst"}))
HR_ANALYST = Principal(subject="henry", roles=frozenset({"hr_analyst"}))


class ScriptedModel(BaseChatModel):
    """Returns the scripted messages in order; records what it was sent."""

    script: list[AIMessage]
    _calls: list[list[BaseMessage]] = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def calls(self) -> list[list[BaseMessage]]:
        return self._calls

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedModel":  # type: ignore[override]
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        self._calls.append(list(messages))
        message = self.script.pop(0) if self.script else AIMessage(content="Done.")
        return ChatResult(generations=[ChatGeneration(message=message)])


def call(name: str, args: dict[str, Any], call_id: str = "c1") -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


class FakeExecutor:
    def __init__(self, error: QueryExecutionError | None = None) -> None:
        self.statements: list[tuple[str, str | None]] = []
        self.error = error
        self.privileges: Mapping[str, Any] = {
            "is_owner": 0,
            "is_writer": 0,
            "is_ddl_admin": 0,
            "denies_writes": 1,
        }
        self.database_permissions = ["CONNECT"]

    async def fetch_all(
        self,
        statement: TextClause,
        params: Mapping[str, Any] | None = None,
        *,
        max_rows: int | None = None,
        execute_as: str | None = None,
    ) -> QueryResult:
        if "IS_ROLEMEMBER" in statement.text:
            return QueryResult(rows=[dict(self.privileges)], truncated=False)
        if "fn_my_permissions" in statement.text:
            granted = [{"permission_name": name} for name in self.database_permissions]
            return QueryResult(rows=granted, truncated=False)
        self.statements.append((statement.text, execute_as))
        if self.error is not None:
            raise self.error
        rows = [{"territory": "Southwest", "revenue": 10.5}, {"territory": "Canada", "revenue": 7}]
        return QueryResult(
            rows=rows,
            truncated=False,
            columns=("territory", "revenue"),
            records=[tuple(r.values()) for r in rows],
        )


class RecordingToolbox(SqlToolbox):
    def __init__(self, executor: FakeExecutor, **settings: Any) -> None:
        super().__init__(
            default_catalogs(),
            executor,
            None,
            TextToSqlSettings(execute_as_user="edi_reader", **settings),
            DatabaseSettings(),
        )
        self.saved: list[tuple[str, str, Department]] = []

    async def save_pending(
        self, question: str, sql: str, department: Department, user_key: str
    ) -> bool:
        self.saved.append((question, sql, department))
        return True


async def run_agent(
    script: list[AIMessage],
    *,
    profile: DepartmentProfile = SALES_PROFILE,
    principal: Principal = SALES,
    executor: FakeExecutor | None = None,
    **settings: Any,
) -> tuple[Any, ScriptedModel, RecordingToolbox, list[dict[str, Any]]]:
    model = ScriptedModel(script=script)
    toolbox = RecordingToolbox(executor or FakeExecutor(), **settings)
    services = AgentServices(
        router=None,  # type: ignore[arg-type]
        retriever=None,  # type: ignore[arg-type]
        rag_model=model,
        answer_model=model,
        settings=AssistantSettings(),
        sql=SqlServices(toolbox, model),
    )
    events: list[dict[str, Any]] = []
    final: Any = {}
    async for part in build_sql_agent(profile).astream(
        {"department": profile.department, "question": "Revenue by territory?"},
        context=AgentContext(principal=principal, services=services),
        stream_mode=["custom", "values"],
        version="v2",
    ):
        if part["type"] == "custom":
            events.append(part["data"])
        else:
            final = part["data"]
    return final["department_results"][0], model, toolbox, events


def attempts(events: list[dict[str, Any]]) -> list[str]:
    return [e["status"] for e in events if e["type"] == "sql_attempt"]


async def test_answer_with_result_table_chart_and_validated_sql() -> None:
    result, model, toolbox, events = await run_agent(
        [
            call("run_sql", {"sql": SALES_SQL}),
            call("propose_chart", {"type": "bar", "x": "territory", "y": ["revenue"]}, "c2"),
            AIMessage(content="Southwest leads with **10.5**."),
        ]
    )

    assert result.status.value == "answered"
    assert result.answer == "Southwest leads with **10.5**."
    data = result.data[0]
    assert data.columns == ["territory", "revenue"]
    assert data.rows == [["Southwest", 10.5], ["Canada", 7]]
    assert data.chart is not None
    assert data.chart.x == "territory"
    assert data.sql is not None
    assert data.sql.startswith("SELECT TOP 500 t.Name")
    executed, execute_as = toolbox._executor.statements[0]  # type: ignore[attr-defined]
    assert executed == data.sql
    assert execute_as == "edi_reader"
    assert toolbox.saved == [("Revenue by territory?", data.sql, Department.SALES)]
    assert attempts(events) == ["ok"]
    # The model saw the result rows as a tool message.
    tool_messages = [m for m in model.calls[-1] if isinstance(m, ToolMessage)]
    assert '"Southwest"' in str(tool_messages[0].content)


async def test_rejected_sql_is_corrected_with_rule_feedback() -> None:
    result, model, toolbox, events = await run_agent(
        [
            call("run_sql", {"sql": "SELECT * FROM Sales.SalesOrderHeader"}),
            call("run_sql", {"sql": SALES_SQL}, "c2"),
            AIMessage(content="Fixed."),
        ]
    )

    assert result.status.value == "answered"
    assert attempts(events) == ["rejected", "ok"]
    feedback = next(m for m in model.calls[1] if isinstance(m, ToolMessage))
    assert "rejected:select_star" in str(feedback.content)
    assert len(toolbox._executor.statements) == 1  # type: ignore[attr-defined]


async def test_hidden_tables_never_reach_the_database() -> None:
    pay = "SELECT AVG(p.Rate) AS r FROM HumanResources.EmployeePayHistory AS p"
    result, model, toolbox, _ = await run_agent(
        [call("run_sql", {"sql": pay}), AIMessage(content="Pay data is not available to you.")],
        profile=HR_PROFILE,
        principal=HR_ANALYST,
    )

    assert result.status.value == "insufficient_evidence"
    assert result.answer == "Pay data is not available to you."
    assert result.data == []
    assert toolbox._executor.statements == []  # type: ignore[attr-defined]
    assert toolbox.saved == []
    # The prompt never mentions the hidden table.
    assert "EmployeePayHistory" not in str(model.calls[0][0].content)


async def test_database_errors_return_only_the_error_class() -> None:
    error = QueryExecutionError("Query failed", "42S22")
    result, model, _, events = await run_agent(
        [call("run_sql", {"sql": SALES_SQL}), AIMessage(content="Could not run it.")],
        executor=FakeExecutor(error),
    )

    feedback = str(next(m for m in model.calls[1] if isinstance(m, ToolMessage)).content)
    assert "database_error:42S22" in feedback
    assert "column name" in feedback
    assert result.status.value == "insufficient_evidence"
    assert attempts(events) == ["error"]


async def test_failed_attempts_are_bounded() -> None:
    bad = call("run_sql", {"sql": "SELECT * FROM Sales.Store"})
    result, _, toolbox, events = await run_agent([bad, bad, bad, bad, bad], max_attempts=2)

    assert attempts(events) == ["rejected", "rejected"]  # later calls hit the attempt limit
    assert result.status.value == "insufficient_evidence"
    assert toolbox._executor.statements == []  # type: ignore[attr-defined]


async def test_successful_queries_count_towards_the_query_limit() -> None:
    good = call("run_sql", {"sql": SALES_SQL})
    result, model, toolbox, events = await run_agent(
        [good, good, good, AIMessage(content="Done.")], max_queries=2
    )

    assert attempts(events) == ["ok", "ok"]
    assert len(toolbox._executor.statements) == 2  # type: ignore[attr-defined]
    feedback = [m for m in model.calls[-1] if isinstance(m, ToolMessage)][-1]
    assert "attempt_limit" in str(feedback.content)
    assert result.data[0].required_permission is Permission.SALES_READ


async def test_memory_search_outage_is_a_tool_error() -> None:
    class BrokenMemory:
        async def search_examples(self, *args: Any, **kwargs: Any) -> list[Any]:
            raise ConnectionError("search down")

    toolbox = RecordingToolbox(FakeExecutor())
    toolbox._memory = BrokenMemory()  # type: ignore[assignment]

    with pytest.raises(SqlToolError) as caught:
        await toolbox.search_examples("revenue", Department.SALES, SALES)
    assert caught.value.code == "memory_unavailable"


async def test_round_limit_forces_an_answer_from_existing_results() -> None:
    describe = call("describe_tables", {"tables": ["Sales.Store"]}, "c9")
    result, model, _, _ = await run_agent(
        [
            call("run_sql", {"sql": SALES_SQL}),
            describe,
            describe,
            describe,
            AIMessage(content="Answer from results."),
        ],
        max_attempts=1,  # 1 + 3 extra rounds
    )

    assert result.status.value == "answered"
    assert result.answer == "Answer from results."
    final_prompt = model.calls[-1]
    assert not any(isinstance(m, ToolMessage) for m in final_prompt)
    assert "Do not call tools" in str(final_prompt[-1].content)


async def test_chart_with_unknown_columns_is_refused() -> None:
    result, model, _, _ = await run_agent(
        [
            call("run_sql", {"sql": SALES_SQL}),
            call("propose_chart", {"type": "pie", "x": "nope", "y": ["revenue"]}, "c2"),
            AIMessage(content="Done."),
        ]
    )

    assert result.data[0].chart is None
    feedback = str([m for m in model.calls[-1] if isinstance(m, ToolMessage)][-1].content)
    assert "unknown_column" in feedback


def test_describe_tables_hides_unavailable_tables() -> None:
    toolbox = RecordingToolbox(FakeExecutor())

    text = toolbox.describe_tables(
        ["HumanResources.EmployeePayHistory", "humanresources.employee"],
        Department.HR,
        HR_ANALYST,
    )

    assert "HumanResources.EmployeePayHistory: not available" in text
    assert "TABLE HumanResources.Employee" in text
    assert "Gender" not in text


async def test_least_privilege_check_rejects_owner_or_writer() -> None:
    executor = FakeExecutor()
    toolbox = RecordingToolbox(executor)
    await toolbox.verify_least_privilege()

    executor.privileges = {**executor.privileges, "is_owner": 1}
    with pytest.raises(LeastPrivilegeError):
        await toolbox.verify_least_privilege()
    executor.privileges = {"is_owner": 0, "is_writer": 0, "is_ddl_admin": 0, "denies_writes": 0}
    with pytest.raises(LeastPrivilegeError):
        await toolbox.verify_least_privilege()


async def test_least_privilege_check_rejects_risky_database_permissions() -> None:
    executor = FakeExecutor()
    toolbox = RecordingToolbox(executor)
    executor.database_permissions = ["CONNECT", "ALTER ANY SCHEMA"]

    with pytest.raises(LeastPrivilegeError, match="ALTER ANY SCHEMA"):
        await toolbox.verify_least_privilege()


def test_long_text_cells_are_cut() -> None:
    assert to_json_value("x" * 1200, 1000) == "x" * 1000 + "\u2026"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("1.50"), 1.5),
        (dt.date(2013, 1, 2), "2013-01-02"),
        (float("nan"), None),
        (b"\x00\x01", "AAE="),
        (True, True),
    ],
)
def test_values_are_json_safe(value: Any, expected: Any) -> None:
    assert to_json_value(value) == expected
