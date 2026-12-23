"""LLM-as-judge metrics from RAGAS, using the separately configured evaluation model.

The judge talks to an OpenAI-compatible chat endpoint (``EDI_EVALUATION_MODEL__*``), e.g. Mistral
at ``https://api.mistral.ai/v1``. Use a different model than the one being judged: models tend to
rate their own output higher. Judge scores are estimates; calibrate them against human labels.
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.config import GenerativeModelSettings

logger = logging.getLogger(__name__)

_CITATION = re.compile(r"\s?\[[SHP]\d{1,3}\]")


class JudgeNotConfiguredError(RuntimeError):
    pass


class QueryEmbedder(Protocol):
    async def embed_query(self, text: str) -> list[float]: ...


def _ragas_embeddings(embedder: QueryEmbedder) -> Any:
    from ragas.embeddings.base import BaseRagasEmbedding

    class _Embeddings(BaseRagasEmbedding):
        """Reuses the platform's query embedder (same model as retrieval)."""

        def embed_text(self, text: str, **kwargs: Any) -> list[float]:
            raise NotImplementedError("the evaluation judge is async only")

        async def aembed_text(self, text: str, **kwargs: Any) -> list[float]:
            return await embedder.embed_query(text)

    return _Embeddings()


@dataclass
class RagasJudge:
    model: str
    _metrics: dict[str, Any]

    async def score(
        self,
        *,
        question: str,
        answer: str,
        contexts: Sequence[str],
        retrieved: Sequence[str],
        reference: str | None,
    ) -> dict[str, float | None]:
        """Faithfulness/relevancy of the answer; context precision/recall of the retrieval.

        ``contexts`` are the passages the answer was generated from, ``retrieved`` everything
        the search returned (ranked). Failing metrics are reported as None, not as 0.
        """
        response = _CITATION.sub("", answer).strip()
        calls: dict[str, dict[str, Any]] = {
            "faithfulness": {
                "user_input": question,
                "response": response,
                "retrieved_contexts": list(contexts),
            },
            "answer_relevancy": {"user_input": question, "response": response},
        }
        if reference:
            calls["context_precision"] = {
                "user_input": question,
                "reference": reference,
                "retrieved_contexts": list(retrieved),
            }
            calls["context_recall"] = {
                "user_input": question,
                "retrieved_contexts": list(retrieved),
                "reference": reference,
            }
            calls["factual_correctness"] = {"response": response, "reference": reference}
        scores: dict[str, float | None] = {}
        for key, kwargs in calls.items():
            try:
                result = await self._metrics[key].ascore(**kwargs)
                scores[key] = _clamp(result.value)
            except Exception as exc:  # one failing judge call must not drop the case
                logger.warning("Judge metric %s failed: %s", key, str(exc)[:500])
                scores[key] = None
        return scores


def _clamp(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return max(0.0, min(1.0, number))


def build_judge(settings: GenerativeModelSettings, embedder: QueryEmbedder) -> RagasJudge:
    if not settings.is_configured or settings.api_key is None or settings.base_url is None:
        raise JudgeNotConfiguredError(
            "Set EDI_EVALUATION_MODEL__PROVIDER, __MODEL, __BASE_URL and __API_KEY "
            "(OpenAI-compatible endpoint) or run with --no-judge"
        )
    from openai import AsyncOpenAI
    from ragas.llms import llm_factory
    from ragas.metrics.collections import (
        AnswerRelevancy,
        ContextPrecisionWithReference,
        ContextRecall,
        FactualCorrectness,
        Faithfulness,
    )

    client = AsyncOpenAI(
        api_key=settings.api_key.get_secret_value(),
        base_url=str(settings.base_url),
        timeout=settings.timeout_seconds,
        max_retries=settings.max_retries,
    )
    model_args: dict[str, Any] = {"temperature": settings.temperature}
    if settings.max_tokens is not None:
        model_args["max_tokens"] = settings.max_tokens
    llm = llm_factory(settings.model or "", provider="openai", client=client, **model_args)
    metrics: dict[str, Any] = {
        "faithfulness": Faithfulness(llm=llm),
        "answer_relevancy": AnswerRelevancy(llm=llm, embeddings=_ragas_embeddings(embedder)),
        "context_precision": ContextPrecisionWithReference(llm=llm),
        "context_recall": ContextRecall(llm=llm),
        # Recall: are the reference facts in the answer? Extra, supported detail is not penalised
        # here; unsupported claims are what faithfulness measures.
        "factual_correctness": FactualCorrectness(llm=llm, mode="recall"),
    }
    return RagasJudge(model=f"{settings.provider}/{settings.model}", _metrics=metrics)
