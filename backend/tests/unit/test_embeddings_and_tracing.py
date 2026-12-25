import json
from typing import Any

import httpx
import pytest

from app.config import EmbeddingModelSettings, LangSmithSettings, Settings
from app.rag.embeddings.factory import (
    MAX_BATCH_CHARS,
    DimensionCheckedEmbeddings,
    EmbeddingConfigurationError,
    EmbeddingRequestError,
    MistralEmbeddingClient,
    batches,
)

SETTINGS = EmbeddingModelSettings(
    provider="mistral",
    model="mistral-embed",
    api_key="key",
    base_url="https://mistral.test/v1",
    dimensions=3,
    max_retries=1,
)


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _sleep(_: float) -> None:
        return None

    monkeypatch.setattr("app.rag.embeddings.factory.asyncio.sleep", _sleep)


def _client(handler: Any) -> MistralEmbeddingClient:
    return MistralEmbeddingClient(
        SETTINGS, httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


async def test_embeddings_are_batched_and_returned_in_input_order() -> None:
    requests: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        requests.append(texts)
        data = [{"index": i, "embedding": [float(len(t)), 0.0, 1.0]} for i, t in enumerate(texts)]
        return httpx.Response(200, json={"data": list(reversed(data))})

    texts = ["a" * 8000, "b" * 8000, "c" * 8000, "d"]
    embedder = DimensionCheckedEmbeddings(_client(handler), 3)

    vectors = await embedder.embed_documents(texts)

    assert [len(r) for r in requests] == [2, 2]
    assert [v[0] for v in vectors] == [8000.0, 8000.0, 8000.0, 1.0]


def test_batches_respect_character_budget() -> None:
    result = batches(["x" * (MAX_BATCH_CHARS - 1), "y", "z"])

    assert [len(b) for b in result] == [2, 1]


async def test_server_errors_are_retried_client_errors_are_not() -> None:
    calls = {"n": 0}

    def flaky(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    with pytest.raises(EmbeddingRequestError, match="HTTP 503"):
        await _client(flaky).aembed_query("q")
    assert calls["n"] == 2

    with pytest.raises(EmbeddingRequestError, match="HTTP 401"):
        await _client(lambda _: httpx.Response(401)).aembed_query("q")


async def test_dimension_mismatch_fails_fast() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}]})

    with pytest.raises(EmbeddingConfigurationError, match="2 dimensions, expected 3"):
        await DimensionCheckedEmbeddings(_client(handler), 3).embed_query("q")


def test_full_langsmith_content_is_rejected_outside_local() -> None:
    with pytest.raises(ValueError, match="only allowed when EDI_ENVIRONMENT"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            environment="staging",
            auth={"issuer_url": "https://idp.test", "audience": "api"},
            langsmith={"enabled": True, "api_key": "k", "content": "full"},
        )
    staging_metadata = Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="staging",
        auth={"issuer_url": "https://idp.test", "audience": "api"},
        langsmith={"enabled": True, "api_key": "k"},
        content_safety={"endpoint": "https://cs.test"},
    )
    assert staging_metadata.langsmith.content.value == "metadata"
    assert not LangSmithSettings(enabled=True).is_configured


@pytest.mark.parametrize(
    "content_safety", [{}, {"endpoint": "https://cs.test", "fail_closed": False}]
)
def test_prompt_shields_are_required_and_fail_closed_outside_local(
    content_safety: dict[str, Any],
) -> None:
    with pytest.raises(ValueError, match="Prompt Shields must be configured"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            environment="production",
            auth={"issuer_url": "https://idp.test", "audience": "api"},
            content_safety=content_safety,
        )
