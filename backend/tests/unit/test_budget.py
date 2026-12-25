import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.config import BudgetSettings, ModelPrice
from app.guardrails.budget import (
    BudgetExceededError,
    BudgetGuard,
    QuestionBudget,
    Usage,
    UsageLedger,
    price_usage,
)
from app.main import create_app
from app.orchestration.service import AssistantService
from app.security.permissions import Department
from tests.unit.test_assistant_graph import (
    DEPARTMENT_ANSWER,
    PRINCIPALS,
    FakeChatModel,
    StubRetriever,
    StubRouter,
    collect,
    default_responder,
    final_of,
    make_service,
)

PRICES = {"fake-model": ModelPrice(input_per_million=2.0, output_per_million=6.0)}


class MeteredModel(FakeChatModel):
    """Reports 40 tokens (30 in, 10 out) per call like a provider would."""

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **_: Any) -> Any:
        message = super()._generate(messages, stop, run_manager).generations[0].message
        metered = AIMessage(
            content=message.content,
            usage_metadata={"input_tokens": 30, "output_tokens": 10, "total_tokens": 40},
            response_metadata={"model_name": "fake-model"},
        )
        return ChatResult(generations=[ChatGeneration(message=metered)])


def metered() -> MeteredModel:
    model = MeteredModel(text=DEPARTMENT_ANSWER)
    model._responder = default_responder
    return model


def budgeted_service(budget: BudgetSettings, router: StubRouter | None = None) -> AssistantService:
    service = make_service(router or StubRouter({Department.HR}), rag_model=metered())[0]
    return AssistantService(service.graph, service.services, budget=BudgetGuard(budget))


def test_usage_is_priced_per_model_and_unpriced_models_are_reported() -> None:
    usage = price_usage(
        {
            "fake-model": {"input_tokens": 1_000_000, "output_tokens": 500_000},
            "other": {"input_tokens": 10, "output_tokens": 5},
        },
        PRICES,
    )

    assert usage.tokens == 1_500_015
    assert usage.cost_usd == pytest.approx(5.0)
    assert usage.unpriced_models == frozenset({"other"})


def test_question_budget_refuses_calls_once_used_up() -> None:
    budget = QuestionBudget(PRICES, max_tokens=50)
    budget.on_chat_model_start({}, [])
    budget.usage_metadata["fake-model"] = {
        "input_tokens": 40,
        "output_tokens": 10,
        "total_tokens": 50,
    }

    with pytest.raises(BudgetExceededError):
        budget.on_chat_model_start({}, [])


def test_ledger_starts_fresh_each_utc_day() -> None:
    day = [dt.date(2026, 12, 24)]
    ledger = UsageLedger(today=lambda: day[0])
    ledger.add("u", Usage(input_tokens=5))

    assert ledger.usage("u").tokens == 5
    day[0] = dt.date(2026, 12, 25)
    assert ledger.usage("u").tokens == 0


def test_question_budget_is_capped_by_the_remaining_daily_tokens() -> None:
    ledger = UsageLedger()
    ledger.add("u", Usage(input_tokens=90))
    guard = BudgetGuard(BudgetSettings(question_tokens=1000, daily_tokens=100), ledger)

    budget = guard.question_budget("u")
    budget.usage_metadata["fake-model"] = {
        "input_tokens": 10,
        "output_tokens": 0,
        "total_tokens": 10,
    }

    with pytest.raises(BudgetExceededError):
        budget.on_chat_model_start({}, [])


async def test_runs_are_metered_and_the_daily_budget_blocks_new_questions() -> None:
    service = budgeted_service(BudgetSettings(daily_tokens=40, prices=PRICES))
    principal = PRINCIPALS["hr"]
    service.check_budget(principal)

    final = final_of(await collect(service.ask(principal, "c1", "Leave rules?")))

    assert final["status"] == "answered"
    usage = service.usage(principal)
    assert usage is not None
    assert usage["tokens"] == 40
    assert usage["cost_usd"] == pytest.approx((30 * 2.0 + 10 * 6.0) / 1_000_000, abs=1e-4)
    assert usage["cost_complete"] is True
    with pytest.raises(BudgetExceededError) as caught:
        service.check_budget(principal)
    assert caught.value.retry_after_seconds
    service.check_budget(PRINCIPALS["sales"])  # per user


class BudgetStoppedRetriever(StubRetriever):
    async def retrieve(self, query: str, department: Department, principal: Any, **_: Any) -> Any:
        raise BudgetExceededError("the token budget for this question is used up")


async def test_department_stopped_by_the_budget_is_reported_as_such() -> None:
    service = make_service(StubRouter({Department.HR}), retriever=BudgetStoppedRetriever())[0]

    final = final_of(await collect(service.ask(PRINCIPALS["hr"], "c1", "Leave rules?")))

    assert final["status"] == "error"
    assert "token budget for this question is used up" in final["answer"]
    assert "The token budget for this question was reached" in " ".join(final["notes"])
    assert not any(n.startswith("Document search failed") for n in final["notes"])


def test_api_refuses_with_budget_exceeded_and_reports_usage(
    settings: Any, verifier: Any, make_token: Any
) -> None:
    service = budgeted_service(BudgetSettings(daily_tokens=40))
    client = TestClient(
        create_app(settings, verifier, assistant_service=service), raise_server_exceptions=False
    )
    headers = {"Authorization": f"Bearer {make_token(['hr_analyst'])}"}
    url = "/api/v1/assistant/conversations/conv-0001/messages?stream=false"

    first = client.post(url, json={"question": "Leave?"}, headers=headers)
    second = client.post(url, json={"question": "Leave?"}, headers=headers)
    usage = client.get("/api/v1/assistant/usage", headers=headers)

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "budget_exceeded"
    assert int(second.headers["Retry-After"]) > 0
    assert usage.status_code == 200
    assert usage.json()["tokens"] == 40
    assert usage.json()["daily_tokens"] == 40
