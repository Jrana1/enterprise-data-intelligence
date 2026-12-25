from collections.abc import Sequence
from typing import Any

import pytest
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from app.rag.models import DocumentMetadata, RetrievedChunk, document_year
from app.rag.retrieval.multi_query import (
    QueryVariants,
    extract_since_year,
    generate_variants,
    multi_query_retrieve,
    reciprocal_rank_fusion,
)
from app.rag.vector_store.azure_search import build_year_filter
from app.security.permissions import Department, Principal
from tests.unit.test_assistant_graph import (
    PRINCIPALS,
    StubRouter,
    chunk,
    collect,
    default_responder,
    final_of,
    make_model,
    make_service,
    progress,
    rag,
)


def variants(*queries: str) -> Any:
    def respond(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        if schema is QueryVariants:
            return QueryVariants(queries=list(queries))
        return default_responder(schema, messages)

    return respond


class RecordingRetriever:
    """Returns a different ranking per query; nothing for year-filtered searches if asked."""

    def __init__(self, empty_with_years: bool = False) -> None:
        self.calls: list[tuple[str, int | None]] = []
        self.empty_with_years = empty_with_years

    async def retrieve(
        self,
        query: str,
        department: Department,
        principal: Principal,
        *,
        since_year: int | None = None,
    ) -> Sequence[RetrievedChunk]:
        self.calls.append((query, since_year))
        if since_year is not None and self.empty_with_years:
            return []
        if query.startswith("variant"):
            return [chunk(department, 2), chunk(department, 1)]
        return [chunk(department, 0), chunk(department, 1)]


@pytest.mark.parametrize(
    ("question", "year"),
    [
        ("What were Nike's revenues in fiscal 2026?", 2026),
        ("Compare 2021 and 2019 contracts", 2019),
        ("What does FAR Part 13 say about 1512 bicycles?", None),
        ("How long is probation?", None),
        ("What was the travel policy before 2021?", None),
        ("Contracts signed until 2019", None),
        ("Rules prior to fiscal 2020 and after 2022", None),
        ("Revenue pre-2015", None),
    ],
)
def test_earliest_year_in_questions(question: str, year: int | None) -> None:
    assert extract_since_year(question) == year


def test_year_filter_keeps_later_and_undated_documents() -> None:
    # A 10-K filed in 2025 still describes notes issued in 2022.
    assert build_year_filter(2022) == "(year ge 2022 or year eq null)"


@pytest.mark.parametrize(
    ("title", "file", "explicit", "year"),
    [
        ("NIKE, Inc. - Form 10-K filed 2025-07-17", "sales/sec-nike.md", None, 2025),
        ("ScansourceInc_20190822_10-K_EX-10.39_11793959 (CUAD contract)", "p/x.pdf", None, 2019),
        ("GitLab Handbook - Relocation", "hr/gitlab-hb-relocation.md", None, None),
        ("GitLab Handbook - Relocation", "hr/gitlab-hb-relocation.md", 2024, 2024),
    ],
)
def test_document_year_from_metadata(
    title: str, file: str, explicit: int | None, year: int | None
) -> None:
    metadata = DocumentMetadata(
        document_id="doc-1",
        title=title,
        department=Department.SALES,
        required_permission="sales:read",  # type: ignore[arg-type]
        file=file,
        year=explicit,
    )

    assert document_year(metadata) == year


def test_rrf_ranks_chunks_found_by_several_queries_first() -> None:
    first = [chunk(Department.HR, 0), chunk(Department.HR, 1)]
    second = [chunk(Department.HR, 2), chunk(Department.HR, 1)]

    fused = reciprocal_rank_fusion([first, second], top_k=2)

    assert [c.chunk.chunk_id for c in fused] == ["hr-1", "hr-0"]


async def test_variants_are_cleaned_deduplicated_and_capped() -> None:
    model = make_model(variants("leave rules", "  Family   leave ", "family leave", "a", "b"))

    found = await generate_variants(model, "Leave rules", "Human Resources", 2)

    assert found == ["Family leave", "a"]


async def test_unusable_variant_output_falls_back_to_the_question() -> None:
    def broken(schema: type[BaseModel], messages: list[BaseMessage]) -> BaseModel:
        return QueryVariants.model_validate({"queries": "not a list"})

    assert await generate_variants(make_model(broken), "q", "HR", 2) == []


async def test_multi_query_searches_each_variant_and_fuses() -> None:
    retriever = RecordingRetriever()
    model = make_model(variants("variant one", "variant two"))

    result = await multi_query_retrieve(
        retriever,
        model,
        "Leave rules",
        Department.HR,
        "Human Resources",
        PRINCIPALS["hr"],
        queries=3,
        top_k=3,
    )

    assert sorted(q for q, _ in retriever.calls) == ["Leave rules", "variant one", "variant two"]
    assert result.queries == ["Leave rules", "variant one", "variant two"]
    assert result.chunks[0].chunk.chunk_id == "hr-1"  # found by all three queries
    assert len(result.chunks) == 3


async def test_year_filter_falls_back_when_it_finds_nothing() -> None:
    retriever = RecordingRetriever(empty_with_years=True)

    result = await multi_query_retrieve(
        retriever,
        make_model(variants()),
        "Revenue in 2026?",
        Department.SALES,
        "Sales",
        PRINCIPALS["sales"],
        queries=1,
        top_k=5,
    )

    assert retriever.calls == [("Revenue in 2026?", 2026), ("Revenue in 2026?", None)]
    assert result.since_year is None
    assert result.chunks


async def test_department_agent_uses_variants_on_the_first_search_only() -> None:
    retriever = RecordingRetriever()
    service, _, _, _ = make_service(
        StubRouter({Department.HR}),
        retriever=retriever,  # type: ignore[arg-type]
        rag_model=rag(responder=variants("variant one")),
    )

    events = await collect(service.ask(PRINCIPALS["hr"], "c1", "Leave rules in 2025?"))

    assert final_of(events)["status"] == "answered"
    assert sorted(retriever.calls) == [
        ("Leave rules in 2025?", 2025),
        ("variant one", 2025),
    ]
    assert progress(events, "query_expanded") == [
        {"type": "query_expanded", "department": "HR", "queries": 2, "since_year": 2025}
    ]
