import asyncio
import json
from typing import Any

import httpx
import pytest

from app.agents.routing.contracts import (
    Capability,
    DepartmentRoute,
    RoutingContext,
    RoutingDecision,
)
from app.agents.routing.jev import (
    CachingRouter,
    FallbackRouter,
    JevRouter,
    RouterUnavailableError,
)
from app.config import RouterFallback, RouterModelSettings
from app.security.permissions import Department

SETTINGS = RouterModelSettings(
    provider="typesafe",
    model="jev-latest",
    base_url="https://api.typesafe.test/v1",
    api_key="secret-key",
    min_confidence=0.6,
    max_retries=1,
)


def _answers(
    sales: float = 0.0,
    hr: float = 0.0,
    purchasing: float = 0.0,
    capability: str = "RAG",
    confidence: float = 0.9,
    in_scope: float = 0.95,
) -> dict[str, Any]:
    return {
        "model": "jev-1.14.0",
        "answers": {
            "needs_sales": {"type": "noul", "noul": sales},
            "needs_hr": {"type": "noul", "noul": hr},
            "needs_purchasing": {"type": "noul", "noul": purchasing},
            "capability": {"type": "choice", "choice": capability, "confidence": confidence},
            "is_in_scope": {"type": "noul", "noul": in_scope},
        },
    }


def _router(handler: Any) -> JevRouter:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return JevRouter(SETTINGS, department_threshold=0.7, client=client)


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _sleep(_: float) -> None:
        return None

    monkeypatch.setattr("app.agents.routing.jev.asyncio.sleep", _sleep)


async def test_jev_request_shape_and_single_department_decision() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_answers(hr=0.93))

    decision = await _router(handler).route(
        "How many days of parental leave do I get?",
        RoutingContext(dashboard_department=Department.HR),
    )

    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == "https://api.typesafe.test/v1/systemone"
    assert request.headers["Authorization"] == "Bearer secret-key"
    assert body["model"] == "jev-latest"
    assert body["state"] == {
        "user_question": "How many days of parental leave do I get?",
        "dashboard_the_user_is_viewing": "HR",
    }
    assert {q["type"] for q in body["questions"].values()} == {"noul", "choice"}
    assert set(body["questions"]["capability"]["criteria"]) == {c.value for c in Capability}
    assert decision.route is DepartmentRoute.HR
    assert decision.departments == frozenset({Department.HR})
    assert decision.capability is Capability.RAG
    assert decision.router_source == "jev:jev-1.14.0"


async def test_multiple_departments_above_threshold_route_to_multi_department() -> None:
    decision = await _router(
        lambda _: httpx.Response(200, json=_answers(sales=0.91, purchasing=0.8, hr=0.4))
    ).route("Compare supplier contract terms with our sales discount policy")

    assert decision.route is DepartmentRoute.MULTI_DEPARTMENT
    assert decision.departments == frozenset({Department.SALES, Department.PURCHASING})
    assert decision.department_confidence == 0.8


@pytest.mark.parametrize(
    ("answers", "route", "capability"),
    [
        (_answers(hr=0.9, in_scope=0.1), DepartmentRoute.UNKNOWN, Capability.CLARIFICATION),
        (_answers(hr=0.5), DepartmentRoute.UNKNOWN, Capability.CLARIFICATION),
        (_answers(hr=0.9, confidence=0.3), DepartmentRoute.HR, Capability.CLARIFICATION),
    ],
)
async def test_low_scores_lead_to_clarification(
    answers: dict[str, Any], route: DepartmentRoute, capability: Capability
) -> None:
    decision = await _router(lambda _: httpx.Response(200, json=answers)).route("hmm?")

    assert decision.route is route
    assert decision.capability is capability


async def test_server_errors_are_retried_and_client_errors_are_not() -> None:
    calls = {"500": 0, "401": 0}

    def failing(status: int) -> Any:
        def handler(_: httpx.Request) -> httpx.Response:
            calls[str(status)] += 1
            return httpx.Response(status, json={"error": "x"})

        return handler

    with pytest.raises(RouterUnavailableError, match="HTTP 500"):
        await _router(failing(500)).route("q")
    with pytest.raises(RouterUnavailableError, match="HTTP 401"):
        await _router(failing(401)).route("q")
    assert calls == {"500": 2, "401": 1}


async def test_malformed_response_is_unavailable_not_a_guess() -> None:
    with pytest.raises(RouterUnavailableError, match="unexpected response"):
        await _router(lambda _: httpx.Response(200, json={"answers": {}})).route("q")


class _StubRouter:
    def __init__(self, decision: RoutingDecision | None) -> None:
        self.decision = decision
        self.calls = 0

    async def route(self, question: str, context: RoutingContext | None = None) -> RoutingDecision:
        self.calls += 1
        if self.decision is None:
            raise RouterUnavailableError("down")
        return self.decision


def _decision(source: str, capability: Capability = Capability.RAG) -> RoutingDecision:
    return RoutingDecision(
        route=DepartmentRoute.SALES,
        departments=frozenset({Department.SALES}),
        capability=capability,
        department_confidence=0.9,
        capability_confidence=0.9,
        router_source=source,
    )


async def test_fail_closed_never_calls_the_fallback() -> None:
    fallback = _StubRouter(_decision("fallback:mistral/x"))
    router = FallbackRouter(_StubRouter(None), RouterFallback.FAIL_CLOSED, fallback)

    decision = await router.route("q")

    assert decision.capability is Capability.CLARIFICATION
    assert decision.router_source == "fail_closed"
    assert fallback.calls == 0


async def test_specialist_llm_fallback_is_used_and_labelled() -> None:
    fallback = _StubRouter(_decision("fallback:mistral/x"))
    unclear = _decision("jev:1", Capability.CLARIFICATION)

    down = await FallbackRouter(_StubRouter(None), RouterFallback.SPECIALIST_LLM, fallback).route(
        "q"
    )
    low_confidence = await FallbackRouter(
        _StubRouter(unclear), RouterFallback.SPECIALIST_LLM, fallback
    ).route("q")
    both_down = await FallbackRouter(
        _StubRouter(unclear), RouterFallback.SPECIALIST_LLM, _StubRouter(None)
    ).route("q")

    assert down.router_source == "fallback:mistral/x"
    assert low_confidence.router_source == "fallback:mistral/x"
    assert both_down == unclear


async def test_cache_reuses_jev_decisions_but_never_degraded_ones() -> None:
    jev_router = _StubRouter(_decision("jev:1"))
    cached = CachingRouter(jev_router, ttl_seconds=60, max_entries=10)
    await cached.route("q")
    await cached.route("q")
    await cached.route("q", RoutingContext(dashboard_department=Department.HR))
    assert jev_router.calls == 2

    degraded = _StubRouter(_decision("fail_closed"))
    cached_degraded = CachingRouter(degraded, ttl_seconds=60, max_entries=10)
    await cached_degraded.route("q")
    await cached_degraded.route("q")
    assert degraded.calls == 2


async def test_cache_is_bounded_and_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr("app.agents.routing.jev.time.monotonic", lambda: clock[0])
    inner = _StubRouter(_decision("jev:1"))
    cached = CachingRouter(inner, ttl_seconds=60, max_entries=2)

    for question in ("a", "b", "c"):
        await cached.route(question)
    await cached.route("a")  # evicted by size
    clock[0] += 61
    await cached.route("c")  # expired

    assert inner.calls == 5


class _SlowRouter:
    async def route(self, question: str, context: RoutingContext | None = None) -> RoutingDecision:
        await asyncio.Event().wait()  # never set; asyncio.sleep is patched in this module
        raise AssertionError("unreachable")


async def test_slow_primary_router_falls_back_within_budget() -> None:
    fallback = _StubRouter(_decision("fallback:mistral/x"))

    via_fallback = await FallbackRouter(
        _SlowRouter(), RouterFallback.SPECIALIST_LLM, fallback, primary_timeout=0.01
    ).route("q")
    closed = await FallbackRouter(
        _SlowRouter(), RouterFallback.FAIL_CLOSED, primary_timeout=0.01
    ).route("q")

    assert via_fallback.router_source == "fallback:mistral/x"
    assert closed.router_source == "fail_closed"
