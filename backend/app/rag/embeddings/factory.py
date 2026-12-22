"""Embedding model, configured independently of the generative models."""

from collections.abc import Sequence

from langchain_core.embeddings import Embeddings
from langchain_mistralai import MistralAIEmbeddings
from langchain_mistralai.embeddings import DummyTokenizer

from app.config import EmbeddingModelSettings

SUPPORTED_PROVIDERS = frozenset({"mistral"})


class EmbeddingConfigurationError(RuntimeError):
    """Embedding model missing or inconsistent with the configured dimensions."""


class DimensionCheckedEmbeddings:
    """Fails fast when the model returns vectors that do not fit the index."""

    def __init__(self, inner: Embeddings, dimensions: int) -> None:
        self._inner = inner
        self.dimensions = dimensions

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
    kwargs: dict[str, object] = {}
    if settings.base_url is not None:
        kwargs["endpoint"] = str(settings.base_url)
    inner = MistralAIEmbeddings(
        model=settings.model or "",
        mistral_api_key=settings.api_key,
        max_retries=settings.max_retries,
        timeout=int(settings.timeout_seconds),
        # The default tries to download a tokenizer from Hugging Face at start-up; batching by
        # character count is conservative (characters >= tokens) and needs no network.
        tokenizer=DummyTokenizer(),
        **kwargs,
    )
    return DimensionCheckedEmbeddings(inner, settings.dimensions)
