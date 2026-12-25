"""Multi-query retrieval: several phrasings of a question, searched in parallel, fused with RRF.

One question often matches its passages only in other words ("parental leave" vs "family and
medical leave"). The RAG model writes a few alternative search queries; each query runs the full
hybrid search (keyword + vector, semantic re-ranking, access filter) and the result lists are
fused with reciprocal rank fusion. The earliest year mentioned in the question becomes a metadata
filter: documents dated before it cannot describe it and are skipped, undated documents stay. If
that filter finds nothing, the search runs without it.
"""

import asyncio
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError

from app.agents.shared.context import Retriever
from app.rag.models import RetrievedChunk
from app.security.permissions import Department, Principal

logger = logging.getLogger(__name__)

RRF_K = 60
_YEAR = re.compile(r"(?<!\d)(19[89]\d|20\d{2})(?!\d)")
# "before 2021", "until 2019", "prior to 2020", "pre-2015": the answer lies in older documents.
_UNTIL = re.compile(
    r"\b(?:before|until|till|prior\s+to|up\s+to|earlier\s+than|through|pre)\W{0,3}"
    r"(?:the\s+)?(?:end\s+of\s+|year\s+|fiscal\s+(?:year\s+)?|fy\s*)?$",
    re.IGNORECASE,
)
_MAX_QUERY_CHARS = 300

VARIANTS_SYSTEM = (
    "You write alternative search queries for a hybrid (keyword + semantic) search over a "
    "company's {department} documents. Given a question, write {count} different search "
    "queries that could find the passages answering it: use synonyms, the formal terms a policy, "
    "contract, regulation or report would use, and spell out abbreviations. Keep each query "
    "short (under 20 words), keep names, numbers and years from the question, and do not add "
    "facts that are not in the question."
)


class QueryVariants(BaseModel):
    # Extra queries are cut in code; a model returning a few too many is not an error.
    queries: list[str] = Field(default_factory=list, max_length=10)


@dataclass(frozen=True)
class MultiQueryResult:
    chunks: list[RetrievedChunk]
    queries: list[str]
    since_year: int | None


def extract_since_year(question: str) -> int | None:
    """The earliest year (1980-2099) mentioned in the question, if any.

    None when a year is an upper bound ("before 2021"): older documents must stay searchable.
    """
    years: list[int] = []
    for match in _YEAR.finditer(question):
        if _UNTIL.search(question[max(0, match.start() - 30) : match.start()]):
            return None
        years.append(int(match.group(1)))
    return min(years) if years else None


async def generate_variants(
    model: BaseChatModel, question: str, department_name: str, count: int
) -> list[str]:
    """Up to ``count`` alternative queries; none when the model's output is unusable."""
    if count <= 0:
        return []
    structured = model.with_structured_output(QueryVariants)
    try:
        raw = await structured.ainvoke(
            [
                SystemMessage(VARIANTS_SYSTEM.format(department=department_name, count=count)),
                HumanMessage(f"Question: {question}"),
            ]
        )
        result = raw if isinstance(raw, QueryVariants) else QueryVariants.model_validate(raw)
    except (ValidationError, OutputParserException) as exc:
        logger.warning("Query variants unusable", extra={"error": type(exc).__name__})
        return []
    seen = {question.strip().lower()}
    variants: list[str] = []
    for query in result.queries:
        cleaned = " ".join(query.split())[:_MAX_QUERY_CHARS]
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            variants.append(cleaned)
    return variants[:count]


def reciprocal_rank_fusion(
    result_lists: Sequence[Sequence[RetrievedChunk]], *, top_k: int, k: int = RRF_K
) -> list[RetrievedChunk]:
    """Fuses ranked lists: score = sum of 1 / (k + rank) over the lists a chunk appears in."""
    scores: dict[str, float] = {}
    best: dict[str, RetrievedChunk] = {}
    for results in result_lists:
        for rank, item in enumerate(results, start=1):
            key = item.chunk.chunk_id
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            current = best.get(key)
            if current is None or _rank(item) > _rank(current):
                best[key] = item
    ordered = sorted(scores, key=lambda key: (-scores[key], key))
    return [best[key] for key in ordered[:top_k]]


async def multi_query_retrieve(
    retriever: Retriever,
    model: BaseChatModel,
    question: str,
    department: Department,
    department_name: str,
    principal: Principal,
    *,
    queries: int,
    top_k: int,
) -> MultiQueryResult:
    """Searches the question and up to ``queries - 1`` variants; fuses the results."""
    variants = await generate_variants(model, question, department_name, queries - 1)
    all_queries = [question, *variants]
    since_year = extract_since_year(question)

    async def search(year: int | None) -> list[list[RetrievedChunk]]:
        return list(
            await asyncio.gather(
                *(_retrieve(retriever, q, department, principal, year) for q in all_queries)
            )
        )

    lists = await search(since_year)
    if since_year is not None and not any(lists):
        # The year filter is a hint, not a rule (e.g. a misdated or undated document).
        lists = await search(None)
        since_year = None
    fused = (
        list(lists[0][:top_k]) if len(lists) == 1 else reciprocal_rank_fusion(lists, top_k=top_k)
    )
    return MultiQueryResult(chunks=fused, queries=all_queries, since_year=since_year)


async def _retrieve(
    retriever: Retriever,
    query: str,
    department: Department,
    principal: Principal,
    since_year: int | None,
) -> list[RetrievedChunk]:
    if since_year is None:
        return list(await retriever.retrieve(query, department, principal))
    return list(await retriever.retrieve(query, department, principal, since_year=since_year))


def _rank(item: RetrievedChunk) -> float:
    return item.reranker_score if item.reranker_score is not None else item.score
