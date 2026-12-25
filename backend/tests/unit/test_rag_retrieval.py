from collections.abc import Iterable, Sequence

import pytest

from app.rag.models import Chunk, RetrievedChunk
from app.rag.retrieval.retriever import DepartmentRetriever, RetrievalDeniedError
from app.rag.vector_store.azure_search import AccessFilterError, build_access_filter
from app.security.permissions import Department, Permission, Principal


def _chunk(department: Department, permission: Permission, chunk_id: str = "c1") -> RetrievedChunk:
    return RetrievedChunk(
        chunk=Chunk(
            chunk_id=chunk_id,
            document_id="doc",
            chunk_index=0,
            title="t",
            content="text",
            department=department,
            required_permission=permission,
        ),
        score=1.0,
    )


class _Embedder:
    def __init__(self) -> None:
        self.calls = 0

    async def embed_query(self, text: str) -> list[float]:
        self.calls += 1
        return [0.0, 1.0]


class _Search:
    def __init__(self, results: list[RetrievedChunk]) -> None:
        self.results = results
        self.calls: list[tuple[set[Department], set[Permission]]] = []

    async def search(
        self,
        query: str,
        vector: Sequence[float],
        *,
        departments: Iterable[Department],
        permissions: Iterable[Permission],
        top_k: int | None = None,
        since_year: int | None = None,
    ) -> list[RetrievedChunk]:
        self.calls.append((set(departments), set(permissions)))
        return self.results


def test_access_filter_restricts_department_and_document_permissions() -> None:
    odata = build_access_filter([Department.HR], [Permission.HR_READ, Permission.MONITORING_READ])

    assert odata == (
        "search.in(department, 'HR', ',') and search.in(required_permission, 'hr:read', ',')"
    )


@pytest.mark.parametrize(
    ("departments", "permissions"),
    [
        ([], [Permission.HR_READ]),
        ([Department.HR], []),
        ([Department.HR], [Permission.MONITORING_READ]),
    ],
)
def test_access_filter_denies_by_default(
    departments: list[Department], permissions: list[Permission]
) -> None:
    with pytest.raises(AccessFilterError):
        build_access_filter(departments, permissions)


async def test_retriever_denies_unreadable_department_before_any_search() -> None:
    embedder = _Embedder()
    search = _Search([])
    retriever = DepartmentRetriever(embedder, search, top_k=5)
    sales_user = Principal(subject="u", roles=frozenset({"sales_analyst"}))

    with pytest.raises(RetrievalDeniedError):
        await retriever.retrieve("salary bands", Department.HR, sales_user)
    assert embedder.calls == 0
    assert search.calls == []


async def test_hr_analyst_search_excludes_sensitive_documents() -> None:
    search = _Search([])
    retriever = DepartmentRetriever(_Embedder(), search, top_k=5)
    hr_analyst = Principal(subject="u", roles=frozenset({"hr_analyst"}))

    await retriever.retrieve("leave policy", Department.HR, hr_analyst)

    assert search.calls == [({Department.HR}, {Permission.HR_READ})]


async def test_retriever_drops_chunks_outside_the_access_filter() -> None:
    allowed = _chunk(Department.HR, Permission.HR_READ, "ok")
    leaked_sensitive = _chunk(Department.HR, Permission.HR_SENSITIVE_READ, "sensitive")
    leaked_department = _chunk(Department.SALES, Permission.SALES_READ, "sales")
    retriever = DepartmentRetriever(
        _Embedder(), _Search([allowed, leaked_sensitive, leaked_department]), top_k=5
    )
    hr_analyst = Principal(subject="u", roles=frozenset({"hr_analyst"}))

    results = await retriever.retrieve("leave", Department.HR, hr_analyst)

    assert [r.chunk.chunk_id for r in results] == ["ok"]


async def test_retriever_drops_chunks_whose_permission_belongs_to_another_department() -> None:
    mislabelled = _chunk(Department.HR, Permission.SALES_READ, "mislabelled")
    retriever = DepartmentRetriever(_Embedder(), _Search([mislabelled]), top_k=5)
    executive = Principal(subject="u", roles=frozenset({"executive"}))

    assert await retriever.retrieve("pay", Department.HR, executive) == []
