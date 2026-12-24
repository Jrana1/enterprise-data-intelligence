"""SQL agent memory in Azure AI Search (Vanna's vector store for DDL, documentation and SQL).

Every query is restricted in the search filter itself to the caller's department, the
permissions the caller holds and ``status eq 'approved'``; pending candidates are only listed for
review. Values in filters come from closed enums or generated IDs, never from user input.
"""

import asyncio
import contextlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from azure.core.credentials import AzureKeyCredential
from azure.core.credentials_async import AsyncTokenCredential
from azure.core.exceptions import ResourceNotFoundError
from azure.identity.aio import DefaultAzureCredential
from azure.search.documents.aio import SearchClient
from azure.search.documents.indexes.aio import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    HnswParameters,
    SearchableField,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SimpleField,
    VectorSearch,
    VectorSearchProfile,
)
from azure.search.documents.models import VectorFilterMode, VectorizedQuery

from app.config import SearchSettings, TextToSqlSettings
from app.rag.vector_store.azure_search import AccessFilterError, SearchStoreError
from app.security.permissions import Department, Permission, Principal
from app.text_to_sql.training import MemoryItem, MemoryKind, MemorySource, MemoryStatus

VECTOR_FIELD = "content_vector"
_PROFILE = "edi-sql-hnsw"
_ALGORITHM = "edi-sql-hnsw-algorithm"
_SELECT = [
    "id",
    "kind",
    "department",
    "required_permission",
    "status",
    "source",
    "title",
    "content",
    "sql",
    "tables",
    "created_by",
]


class Embedder(Protocol):
    async def embed_query(self, text: str) -> list[float]: ...

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class MemoryContext:
    """What the SQL agent retrieved for one question (all within the caller's access)."""

    examples: list[MemoryItem] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    documentation: list[MemoryItem] = field(default_factory=list)


def memory_filter(
    department: Department, permissions: Iterable[Permission], status: MemoryStatus
) -> str:
    perms = sorted(Permission(p).value for p in permissions)
    if not perms:
        raise AccessFilterError("no permissions")
    return (
        f"department eq '{Department(department).value}' and "
        f"search.in(required_permission, '{','.join(perms)}', ',') and "
        f"status eq '{MemoryStatus(status).value}'"
    )


def build_memory_index(name: str, dimensions: int) -> SearchIndex:
    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True),
        SimpleField(name="kind", type=SearchFieldDataType.String, filterable=True, facetable=True),
        SimpleField(
            name="department", type=SearchFieldDataType.String, filterable=True, facetable=True
        ),
        SimpleField(name="required_permission", type=SearchFieldDataType.String, filterable=True),
        SimpleField(
            name="status", type=SearchFieldDataType.String, filterable=True, facetable=True
        ),
        SimpleField(name="source", type=SearchFieldDataType.String, filterable=True),
        SearchableField(name="title", type=SearchFieldDataType.String),
        SearchableField(
            name="content", type=SearchFieldDataType.String, analyzer_name="en.microsoft"
        ),
        SimpleField(name="sql", type=SearchFieldDataType.String),
        SimpleField(
            name="tables",
            type=SearchFieldDataType.Collection(SearchFieldDataType.String),
            filterable=True,
        ),
        # Filterable for the per-user daily limit of pending queries.
        SimpleField(name="created_by", type=SearchFieldDataType.String, filterable=True),
        SimpleField(
            name="created_at",
            type=SearchFieldDataType.DateTimeOffset,
            sortable=True,
            filterable=True,
        ),
        SearchField(
            name=VECTOR_FIELD,
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            vector_search_dimensions=dimensions,
            vector_search_profile_name=_PROFILE,
        ),
    ]
    vector_search = VectorSearch(
        algorithms=[
            HnswAlgorithmConfiguration(name=_ALGORITHM, parameters=HnswParameters(metric="cosine"))
        ],
        profiles=[VectorSearchProfile(name=_PROFILE, algorithm_configuration_name=_ALGORITHM)],
    )
    return SearchIndex(name=name, fields=fields, vector_search=vector_search)


def _to_document(item: MemoryItem, vector: Sequence[float]) -> dict[str, Any]:
    return {
        "id": item.id,
        "kind": item.kind.value,
        "department": item.department.value,
        "required_permission": item.required_permission.value,
        "status": item.status.value,
        "source": item.source.value,
        "title": item.title,
        "content": item.content,
        "sql": item.sql,
        "tables": list(item.tables),
        "created_by": item.created_by,
        "created_at": datetime.now(UTC).isoformat(),
        VECTOR_FIELD: list(vector),
    }


def _to_item(result: dict[str, Any]) -> MemoryItem:
    return MemoryItem(
        id=str(result["id"]),
        kind=MemoryKind(result["kind"]),
        department=Department(result["department"]),
        required_permission=Permission(result["required_permission"]),
        status=MemoryStatus(result["status"]),
        source=MemorySource(result["source"]),
        title=str(result.get("title") or ""),
        content=str(result.get("content") or ""),
        sql=str(result.get("sql") or ""),
        tables=tuple(result.get("tables") or ()),
        created_by=str(result.get("created_by") or ""),
    )


class SqlMemoryStore:
    def __init__(
        self, search: SearchSettings, settings: TextToSqlSettings, embedder: Embedder
    ) -> None:
        if search.endpoint is None:
            raise SearchStoreError("Azure AI Search is not configured (EDI_SEARCH__ENDPOINT)")
        self._search = search
        self._settings = settings
        self._embedder = embedder
        self._endpoint = str(search.endpoint).rstrip("/")
        self._credential: AzureKeyCredential | AsyncTokenCredential
        self._owned_credential: DefaultAzureCredential | None = None
        if search.api_key is not None:
            self._credential = AzureKeyCredential(search.api_key.get_secret_value())
        else:
            self._owned_credential = DefaultAzureCredential()
            self._credential = self._owned_credential
        self._client = SearchClient(self._endpoint, settings.memory_index, self._credential)

    async def close(self) -> None:
        await self._client.close()
        if self._owned_credential is not None:
            await self._owned_credential.close()

    async def ensure_index(self, dimensions: int, *, recreate: bool = False) -> None:
        index = build_memory_index(self._settings.memory_index, dimensions)
        async with SearchIndexClient(self._endpoint, self._credential) as client:
            if recreate:
                with contextlib.suppress(ResourceNotFoundError):
                    await client.delete_index(self._settings.memory_index)
            await client.create_or_update_index(index)

    async def upsert(self, items: Sequence[MemoryItem]) -> int:
        if not items:
            return 0
        vectors = await self._embedder.embed_documents([i.embedding_text for i in items])
        documents = [_to_document(i, v) for i, v in zip(items, vectors, strict=True)]
        for start in range(0, len(documents), 100):
            results = await self._client.merge_or_upload_documents(documents[start : start + 100])
            failed = [r.key for r in results if not r.succeeded]
            if failed:
                raise SearchStoreError(f"{len(failed)} memory items failed to upload")
        return len(documents)

    async def delete(self, ids: Sequence[str]) -> None:
        if ids:
            await self._client.delete_documents([{"id": i} for i in ids])

    async def ids_by_source(self, source: MemorySource) -> list[str]:
        async with asyncio.timeout(self._search.timeout_seconds):
            results = await self._client.search(
                search_text="*",
                filter=f"source eq '{MemorySource(source).value}'",
                select=["id"],
                top=1000,
            )
            return [str(r["id"]) async for r in results]

    async def retrieve(
        self, question: str, department: Department, principal: Principal
    ) -> MemoryContext:
        """Similar approved question-SQL pairs, relevant tables and documentation."""
        if department not in principal.departments:
            raise PermissionError(f"no read access to {department} data")
        vector = await self._embedder.embed_query(question)
        access = memory_filter(department, principal.permissions, MemoryStatus.APPROVED)
        settings = self._settings
        examples, tables, docs = await asyncio.gather(
            self._search_kind(
                question, vector, access, MemoryKind.QUESTION_SQL, settings.examples_k
            ),
            self._search_kind(question, vector, access, MemoryKind.DDL, settings.tables_k * 2),
            self._search_kind(
                question, vector, access, MemoryKind.DOCUMENTATION, settings.documentation_k
            ),
        )
        ranked_tables: list[str] = []
        for item in tables:  # variants of one table at several levels collapse to the table
            if item.title not in ranked_tables:
                ranked_tables.append(item.title)
        return MemoryContext(
            examples=examples,
            tables=ranked_tables[: settings.tables_k],
            documentation=docs,
        )

    async def search_examples(
        self, query: str, department: Department, principal: Principal, top: int
    ) -> list[MemoryItem]:
        """Agent tool: look for more approved examples with a reformulated query."""
        if department not in principal.departments:
            raise PermissionError(f"no read access to {department} data")
        vector = await self._embedder.embed_query(query)
        access = memory_filter(department, principal.permissions, MemoryStatus.APPROVED)
        return await self._search_kind(query, vector, access, MemoryKind.QUESTION_SQL, top)

    async def _search_kind(
        self,
        query: str,
        vector: Sequence[float],
        access: str,
        kind: MemoryKind,
        top: int,
    ) -> list[MemoryItem]:
        if top <= 0:
            return []
        async with asyncio.timeout(self._search.timeout_seconds):
            results = await self._client.search(
                search_text=query,
                vector_queries=[
                    VectorizedQuery(
                        vector=list(vector),
                        k_nearest_neighbors=max(top * 3, 10),
                        fields=VECTOR_FIELD,
                    )
                ],
                vector_filter_mode=VectorFilterMode.PRE_FILTER,
                filter=f"{access} and kind eq '{MemoryKind(kind).value}'",
                select=_SELECT,
                top=top,
            )
            return [_to_item(r) async for r in results]

    async def list_by_status(
        self, status: MemoryStatus, department: Department | None = None, top: int = 100
    ) -> list[MemoryItem]:
        """Review listing (operators only; not exposed to the assistant)."""
        conditions = [f"status eq '{MemoryStatus(status).value}'"]
        if department is not None:
            conditions.append(f"department eq '{Department(department).value}'")
        async with asyncio.timeout(self._search.timeout_seconds):
            results = await self._client.search(
                search_text="*",
                filter=" and ".join(conditions),
                select=_SELECT,
                order_by=["created_at desc"],
                top=top,
            )
            return [_to_item(r) async for r in results]

    async def get(self, item_id: str) -> MemoryItem | None:
        try:
            result = await self._client.get_document(key=item_id, selected_fields=_SELECT)
        except ResourceNotFoundError:
            return None
        return _to_item(result)

    async def set_status(self, item_id: str, status: MemoryStatus) -> None:
        await self._client.merge_documents([{"id": item_id, "status": MemoryStatus(status).value}])

    async def pending_count_since(self, created_by: str, since: datetime) -> int:
        """Pending items one user created since `since` (review queue flooding guard)."""
        user = created_by.replace("'", "''")
        condition = (
            f"status eq '{MemoryStatus.PENDING.value}' and created_by eq '{user}' "
            f"and created_at ge {since.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        )
        async with asyncio.timeout(self._search.timeout_seconds):
            results = await self._client.search(
                search_text="*", filter=condition, include_total_count=True, top=0
            )
            return int(await results.get_count() or 0)

    async def save_pending(self, item: MemoryItem, *, daily_limit: int | None = None) -> bool:
        """Stores a candidate unless it exists already or the user reached `daily_limit`."""
        if item.status is not MemoryStatus.PENDING:
            raise ValueError("only pending items are saved from user queries")
        if await self.get(item.id) is not None:
            return False
        if daily_limit is not None:
            since = datetime.now(UTC) - timedelta(days=1)
            if await self.pending_count_since(item.created_by, since) >= daily_limit:
                return False
        await self.upsert([item])
        return True
