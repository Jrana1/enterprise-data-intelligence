import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.routing.contracts import Capability, RoutingContext, RoutingDecision
from app.main import create_app
from app.security.permissions import Department
from tests.unit.test_assistant_graph import StubRouter, make_service

CONVERSATION = "/api/v1/assistant/conversations/conv-0001"
MESSAGES = f"{CONVERSATION}/messages"
CLARIFY = f"{CONVERSATION}/clarification"


def _auth(make_token: Any, roles: list[str], **claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(roles, **claims)}"}


def _client(settings: Any, verifier: Any, router: Any) -> TestClient:
    service = make_service(router)[0]
    return TestClient(
        create_app(settings, verifier, assistant_service=service), raise_server_exceptions=False
    )


def _sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n"))
        events.append((lines["event"], json.loads(lines["data"])))
    return events


@pytest.fixture
def hr_client(settings: Any, verifier: Any) -> TestClient:
    return _client(settings, verifier, StubRouter({Department.HR}))


def test_requires_authentication(hr_client: TestClient) -> None:
    response = hr_client.post(MESSAGES, json={"question": "leave?"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "http_401"


@pytest.mark.parametrize("roles", [["knowledge_admin"], ["platform_admin"], []])
def test_requires_a_department_permission(
    hr_client: TestClient, make_token: Any, roles: list[str]
) -> None:
    response = hr_client.post(
        MESSAGES, json={"question": "leave?"}, headers=_auth(make_token, roles)
    )

    assert response.status_code == 403


def test_unconfigured_assistant_is_unavailable(client: TestClient, make_token: Any) -> None:
    response = client.post(
        MESSAGES, json={"question": "leave?"}, headers=_auth(make_token, ["hr_analyst"])
    )

    assert response.status_code == 503
    assert response.json()["error"]["message"] == "Assistant is unavailable"


def test_startup_without_models_disables_assistant_instead_of_failing(
    settings: Any, verifier: Any, make_token: Any
) -> None:
    with TestClient(create_app(settings, verifier)) as client:
        response = client.post(
            MESSAGES, json={"question": "leave?"}, headers=_auth(make_token, ["hr_analyst"])
        )

    assert response.status_code == 503


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v1/assistant/conversations/bad id!/messages", {"question": "q"}),
        ("/api/v1/assistant/conversations/short/messages", {"question": "q"}),
        (MESSAGES, {"question": ""}),
        (MESSAGES, {"question": "   "}),
        (MESSAGES, {"question": "x" * 2001}),
        (MESSAGES, {"question": "q", "dashboard_department": "FINANCE"}),
    ],
)
def test_rejects_invalid_requests(
    hr_client: TestClient, make_token: Any, path: str, body: dict[str, Any]
) -> None:
    response = hr_client.post(path, json=body, headers=_auth(make_token, ["hr_analyst"]))

    assert response.status_code == 422


def test_streams_progress_and_final_answer(hr_client: TestClient, make_token: Any) -> None:
    response = hr_client.post(
        MESSAGES, json={"question": "How much leave?"}, headers=_auth(make_token, ["hr_analyst"])
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _sse(response.text)
    kinds = [name for name, _ in events]
    assert kinds[-1] == "answer"
    assert {"routing", "authorized", "retrieval", "department_finished"} <= {
        data["type"] for name, data in events if name == "progress"
    }
    answer = events[-1][1]
    assert answer["status"] == "answered"
    assert answer["citations"][0]["ref"] == "H1"


def test_json_mode_and_refusal_for_unreadable_department(
    hr_client: TestClient, make_token: Any
) -> None:
    response = hr_client.post(
        f"{MESSAGES}?stream=false",
        json={"question": "Salary bands?"},
        headers=_auth(make_token, ["sales_analyst"]),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["event"] == "answer"
    assert body["data"]["status"] == "refused"
    assert body["data"]["citations"] == []


def test_clarification_round_trip(settings: Any, verifier: Any, make_token: Any) -> None:
    client = _client(settings, verifier, StubRouter(set(), Capability.CLARIFICATION))
    headers = _auth(make_token, ["hr_analyst"])

    first = client.post(f"{MESSAGES}?stream=false", json={"question": "it?"}, headers=headers)
    assert first.json()["event"] == "clarification"
    assert [o["value"] for o in first.json()["data"]["options"]] == ["HR"]

    resumed = client.post(f"{CLARIFY}?stream=false", json={"departments": ["HR"]}, headers=headers)
    assert resumed.status_code == 200
    assert resumed.json()["data"]["status"] == "answered"

    again = client.post(CLARIFY, json={"departments": ["HR"]}, headers=headers)
    assert again.status_code == 409


def test_conversation_history_is_private(hr_client: TestClient, make_token: Any) -> None:
    owner = _auth(make_token, ["hr_analyst"])
    hr_client.post(f"{MESSAGES}?stream=false", json={"question": "Leave?"}, headers=owner)

    mine = hr_client.get(CONVERSATION, headers=owner).json()
    other = hr_client.get(CONVERSATION, headers=_auth(make_token, ["hr_analyst"], sub="bob"))

    assert [m["role"] for m in mine["messages"]] == ["user", "assistant"]
    assert other.json()["messages"] == []


class _ExplodingRouter:
    async def route(self, question: str, context: RoutingContext | None = None) -> RoutingDecision:
        raise RuntimeError("secret internal detail")


def test_stream_errors_are_generic(settings: Any, verifier: Any, make_token: Any) -> None:
    client = _client(settings, verifier, _ExplodingRouter())

    response = client.post(
        MESSAGES, json={"question": "leave?"}, headers=_auth(make_token, ["hr_analyst"])
    )

    events = _sse(response.text)
    assert events[-1][0] == "error"
    assert events[-1][1]["code"] == "assistant_error"
    assert "secret" not in response.text


def test_rate_limit_returns_429_with_retry_after(
    settings: Any, verifier: Any, make_token: Any
) -> None:
    limited = settings.model_copy(
        update={"assistant": settings.assistant.model_copy(update={"requests_per_minute": 1})}
    )
    client = _client(limited, verifier, StubRouter({Department.HR}))
    headers = _auth(make_token, ["hr_analyst"])

    first = client.post(f"{MESSAGES}?stream=false", json={"question": "Leave?"}, headers=headers)
    second = client.post(f"{MESSAGES}?stream=false", json={"question": "Leave?"}, headers=headers)
    other_user = client.post(
        f"{MESSAGES}?stream=false",
        json={"question": "Leave?"},
        headers=_auth(make_token, ["hr_analyst"], sub="someone-else"),
    )

    assert first.status_code == 200
    assert second.status_code == 429
    assert int(second.headers["Retry-After"]) > 0
    assert other_user.status_code == 200


def test_concurrency_slot_is_released_after_each_request(
    settings: Any, verifier: Any, make_token: Any
) -> None:
    single = settings.model_copy(
        update={"assistant": settings.assistant.model_copy(update={"max_concurrent_requests": 1})}
    )
    client = _client(single, verifier, StubRouter({Department.HR}))
    headers = _auth(make_token, ["hr_analyst"])

    streamed = client.post(MESSAGES, json={"question": "Leave?"}, headers=headers)
    as_json = client.post(f"{MESSAGES}?stream=false", json={"question": "More?"}, headers=headers)
    not_pending = client.post(CLARIFY, json={"departments": ["HR"]}, headers=headers)
    after_conflict = client.post(
        f"{MESSAGES}?stream=false", json={"question": "Again?"}, headers=headers
    )

    assert streamed.status_code == 200
    assert as_json.status_code == 200
    assert not_pending.status_code == 409
    assert after_conflict.status_code == 200
