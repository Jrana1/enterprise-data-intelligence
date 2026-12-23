"""Embedding model, configured independently of the generative models."""

import asyncio
from collections.abc import Sequence
from typing import Any

import httpx

from app.config import EmbeddingModelSettings

SUPPORTED_PROVIDERS = frozenset({"mistral"})
DEFAULT_MISTRAL_URL = "https://api.mistral.ai/v1"
# Mistral accepts up to 16k tokens per request. Batching by characters with a conservative
# budget avoids a tokenizer download (number-heavy text can be ~1.5 characters per token).
MAX_BATCH_CHARS = 20_000
MAX_BATCH_ITEMS = 64


class EmbeddingConfigurationError(RuntimeError):
    """Embedding model missing or inconsistent with the configured dimensions."""


class EmbeddingRequestError(RuntimeError):
    """The embedding API failed after retries."""


class MistralEmbeddingClient:
    """Minimal async client for POST {base_url}/embeddings."""

    def __init__(
        self, settings: EmbeddingModelSettings, client: httpx.AsyncClient | None = None
    ) -> None:
        if settings.api_key is None or not settings.model:
            raise EmbeddingConfigurationError("Mistral embedding model or key missing")
        self._model = settings.model
        self._retries = settings.max_retries
        base_url = str(settings.base_url or DEFAULT_MISTRAL_URL).rstrip("/")
        self._url = f"{base_url}/embeddings"
        self._headers = {"Authorization": f"Bearer {settings.api_key.get_secret_value()}"}
        self._client = client or httpx.AsyncClient(timeout=settings.timeout_seconds)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for batch in batches(texts):
            vectors.extend(await self._embed(batch))
        return vectors

    async def aembed_query(self, text: str) -> list[float]:
        return (await self._embed([text]))[0]

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        payload = {"model": self._model, "input": texts}
        last_error = "no attempt made"
        for attempt in range(self._retries + 1):
            if attempt:
                await asyncio.sleep(min(0.5 * 2**attempt, 8.0))
            try:
                response = await self._client.post(self._url, json=payload, headers=self._headers)
            except httpx.HTTPError as exc:
                last_error = type(exc).__name__
                continue
            if response.status_code == 200:
                body: dict[str, Any] = response.json()
                data = sorted(body["data"], key=lambda item: int(item["index"]))
                return [[float(x) for x in item["embedding"]] for item in data]
            last_error = f"HTTP {response.status_code}"
            if response.status_code < 500 and response.status_code != 429:
                break
        raise EmbeddingRequestError(f"Mistral embeddings failed: {last_error}")


def batches(texts: Sequence[str]) -> list[list[str]]:
    result: list[list[str]] = []
    current: list[str] = []
    size = 0
    for text in texts:
        if current and (size + len(text) > MAX_BATCH_CHARS or len(current) >= MAX_BATCH_ITEMS):
            result.append(current)
            current, size = [], 0
        current.append(text)
        size += len(text)
    if current:
        result.append(current)
    return result


class DimensionCheckedEmbeddings:
    """Fails fast when the model returns vectors that do not fit the index."""

    def __init__(self, inner: MistralEmbeddingClient, dimensions: int) -> None:
        self._inner = inner
        self.dimensions = dimensions

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = await self._inner.aembed_documents(list(texts))
        if len(vectors) != len(texts):
            raise EmbeddingConfigurationError("embedding count does not match input count")
        for vector in vectors:
            self._check(vector)
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vector = await self._inner.aembed_query(text)
        self._check(vector)
        return vector

    def _check(self, vector: Sequence[float]) -> None:
        if len(vector) != self.dimensions:
            raise EmbeddingConfigurationError(
                f"embedding has {len(vector)} dimensions, expected {self.dimensions} "
                "(EDI_EMBEDDING_MODEL__DIMENSIONS)"
            )


def build_embeddings(settings: EmbeddingModelSettings) -> DimensionCheckedEmbeddings:
    if not settings.is_configured or settings.api_key is None or settings.dimensions is None:
        raise EmbeddingConfigurationError(
            "Embedding model is not configured (EDI_EMBEDDING_MODEL__PROVIDER/MODEL/API_KEY/"
            "DIMENSIONS)"
        )
    if settings.provider not in SUPPORTED_PROVIDERS:
        raise EmbeddingConfigurationError(f"Unsupported embedding provider {settings.provider!r}")
    return DimensionCheckedEmbeddings(MistralEmbeddingClient(settings), settings.dimensions)
