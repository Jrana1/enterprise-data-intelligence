"""Azure AI Search vector store.

Security: every query carries an OData filter on ``department`` and ``required_permission`` built
from the caller's permissions, and vector search uses pre-filtering, so documents the caller may
not read are never scored or returned. There is no post-filtering.
"""

import asyncio
import contextlib
from collections.abc import Iterable, Sequence
from typing import Any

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
    SemanticConfiguration,
    SemanticField,
    SemanticPrioritizedFields,
    SemanticSearch,
    SimpleField,
    VectorSearch,
    VectorSearchProfile,
)
from azure.search.documents.models import QueryType, VectorFilterMode, VectorizedQuery

from app.config import SearchSettings
from app.rag.models import Chunk, RetrievedChunk
from app.security.permissions import Department, Permission

VECTOR_FIELD = "content_vector"
_HNSW_PROFILE = "edi-hnsw"
_HNSW_ALGORITHM = "edi-hnsw-algorithm"
_SELECT = [
    "id",
    "document_id",
    "chunk_index",
    "title",
    "section",
    "content",
    "department",
    "required_permission",
    "source_url",
    "synthetic",
    "year",
    "version",
]
DOCUMENT_PERMISSIONS = frozenset(
    {
        Permission.SALES_READ,
        Permission.HR_READ,
        Permission.HR_SENSITIVE_READ,
        Permission.PURCHASING_READ,
    }
)


class SearchStoreError(RuntimeError):
    pass


class AccessFilterError(ValueError):
    """Refusing to build a query that could return documents without an access restriction."""


def build_access_filter(
    departments: Iterable[Department], permissions: Iterable[Permission]
) -> str:
    """OData filter limiting results to readable departments and document permissions.

    Values come from closed enums, never from user input. Empty sets raise instead of producing
    an unrestricted query (deny by default).
    """
    dept_values = sorted({Department(d).value for d in departments})
    perm_values = sorted({Permission(p).value for p in permissions} & DOCUMENT_PERMISSIONS)
    if not dept_values or not perm_values:
        raise AccessFilterError("no readable departments or document permissions")
    return (
        f"search.in(department, '{','.join(dept_values)}', ',') and "
        f"search.in(required_permission, '{','.join(perm_values)}', ',')"
    )


def build_year_filter(since_year: int) -> str:
    """Documents dated in or after `since_year`, plus undated ones (handbooks, regulations).

    No upper bound: reports and filings describe earlier years (a 2025 10-K covers 2022 notes).
    """
    return f"(year ge {int(since_year)} or year eq null)"


def build_index(name: str, dimensions: int, semantic_configuration: str | None) -> SearchIndex:
    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True),
        SimpleField(name="document_id", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="chunk_index", type=SearchFieldDataType.Int32, sortable=True),
        SearchableField(name="title", type=SearchFieldDataType.String),
        SearchableField(name="section", type=SearchFieldDataType.String),
        SearchableField(
            name="content", type=SearchFieldDataType.String, analyzer_name="en.microsoft"
        ),
        SimpleField(
            name="department", type=SearchFieldDataType.String, filterable=True, facetable=True
        ),
        SimpleField(name="required_permission", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="source_url", type=SearchFieldDataType.String),
        SimpleField(name="synthetic", type=SearchFieldDataType.Boolean, filterable=True),
        # Metadata filters (query years); added to existing indexes by ensure_index.
        SimpleField(name="year", type=SearchFieldDataType.Int32, filterable=True, facetable=True),
        SimpleField(name="version", type=SearchFieldDataType.String, filterable=True),
        SearchField(
            name=VECTOR_FIELD,
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            vector_search_dimensions=dimensions,
            vector_search_profile_name=_HNSW_PROFILE,
        ),
    ]
    vector_search = VectorSearch(
        algorithms=[
            HnswAlgorithmConfiguration(
                name=_HNSW_ALGORITHM, parameters=HnswParameters(metric="cosine")
            )
        ],
        profiles=[
            VectorSearchProfile(name=_HNSW_PROFILE, algorithm_configuration_name=_HNSW_ALGORITHM)
        ],
    )
    semantic_search = None
    if semantic_configuration:
        semantic_search = SemanticSearch(
            configurations=[
                SemanticConfiguration(
                    name=semantic_configuration,
                    prioritized_fields=SemanticPrioritizedFields(
                        title_field=SemanticField(field_name="title"),
                        content_fields=[SemanticField(field_name="content")],
                        keywords_fields=[SemanticField(field_name="section")],
                    ),
                )
            ]
        )
    return SearchIndex(
        name=name, fields=fields, vector_search=vector_search, semantic_search=semantic_search
    )


class AzureSearchStore:
    def __init__(self, settings: SearchSettings) -> None:
        if settings.endpoint is None:
            raise SearchStoreError("Azure AI Search is not configured (EDI_SEARCH__ENDPOINT)")
        self._settings = settings
        self._endpoint = str(settings.endpoint).rstrip("/")
        self._credential: AzureKeyCredential | AsyncTokenCredential
        self._owned_credential: DefaultAzureCredential | None = None
        if settings.api_key is not None:
            self._credential = AzureKeyCredential(settings.api_key.get_secret_value())
        else:
            self._owned_credential = DefaultAzureCredential()
            self._credential = self._owned_credential
        self._client = SearchClient(self._endpoint, settings.index_name, self._credential)

    async def close(self) -> None:
        await self._client.close()
        if self._owned_credential is not None:
            await self._owned_credential.close()

    async def ensure_index(self, dimensions: int, *, recreate: bool = False) -> None:
        index = build_index(
            self._settings.index_name, dimensions, self._settings.semantic_configuration
        )
        async with SearchIndexClient(self._endpoint, self._credential) as client:
            if recreate:
                with contextlib.suppress(ResourceNotFoundError):
                    await client.delete_index(self._settings.index_name)
            await client.create_or_update_index(index)

    async def replace_document(
        self, document_id: str, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]
    ) -> int:
        """Upload a document's chunks and delete chunks left over from a longer old version."""
        if len(chunks) != len(vectors):
            raise SearchStoreError("chunk and vector counts differ")
        new_ids = {c.chunk_id for c in chunks}
        stale = [i for i in await self._chunk_ids(document_id) if i not in new_ids]
        documents: list[dict[str, Any]] = [
            {
                "id": c.chunk_id,
                "document_id": c.document_id,
                "chunk_index": c.chunk_index,
                "title": c.title,
                "section": c.section,
                "content": c.content,
                "department": c.department.value,
                "required_permission": c.required_permission.value,
                "source_url": c.source_url,
                "synthetic": c.synthetic,
                "year": c.year,
                "version": c.version,
                VECTOR_FIELD: list(v),
            }
            for c, v in zip(chunks, vectors, strict=True)
        ]
        for start in range(0, len(documents), 100):
            results = await self._client.merge_or_upload_documents(documents[start : start + 100])
            failed = [r.key for r in results if not r.succeeded]
            if failed:
                raise SearchStoreError(f"{len(failed)} chunks failed to upload for {document_id}")
        if stale:
            await self._client.delete_documents([{"id": i} for i in stale])
        return len(documents)

    async def set_document_fields(self, document_id: str, fields: dict[str, Any]) -> int:
        """Merges metadata fields into every chunk of a document (no re-embedding)."""
        ids = await self._chunk_ids(document_id)
        for start in range(0, len(ids), 100):
            batch = [{"id": i, **fields} for i in ids[start : start + 100]]
            results = await self._client.merge_documents(batch)
            failed = [r.key for r in results if not r.succeeded]
            if failed:
                raise SearchStoreError(f"{len(failed)} chunks not updated for {document_id}")
        return len(ids)

    async def _chunk_ids(self, document_id: str) -> list[str]:
        escaped = document_id.replace("'", "''")
        async with asyncio.timeout(self._settings.timeout_seconds):
            results = await self._client.search(
                search_text="*", filter=f"document_id eq '{escaped}'", select=["id"], top=1000
            )
            return [str(r["id"]) async for r in results]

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
        """Hybrid (keyword + vector) search restricted to what the caller may read.

        `since_year` keeps documents dated in or after that year, and undated documents.
        """
        access_filter = build_access_filter(departments, permissions)
        if since_year is not None:
            access_filter += f" and {build_year_filter(since_year)}"
        top = top_k or self._settings.top_k
        semantic = self._settings.semantic_configuration
        async with asyncio.timeout(self._settings.timeout_seconds):
            results = await self._client.search(
                search_text=query,
                vector_queries=[
                    VectorizedQuery(
                        vector=list(vector),
                        k_nearest_neighbors=self._settings.vector_k,
                        fields=VECTOR_FIELD,
                    )
                ],
                vector_filter_mode=VectorFilterMode.PRE_FILTER,
                filter=access_filter,
                select=_SELECT,
                top=top,
                query_type=QueryType.SEMANTIC if semantic else None,
                semantic_configuration_name=semantic,
            )
            return [_to_retrieved(r) async for r in results]


def _to_retrieved(result: dict[str, Any]) -> RetrievedChunk:
    chunk = Chunk(
        chunk_id=str(result["id"]),
        document_id=str(result["document_id"]),
        chunk_index=int(result.get("chunk_index") or 0),
        title=str(result.get("title") or ""),
        section=str(result.get("section") or ""),
        content=str(result.get("content") or ""),
        department=Department(result["department"]),
        required_permission=Permission(result["required_permission"]),
        source_url=result.get("source_url"),
        synthetic=bool(result.get("synthetic")),
        year=int(result["year"]) if result.get("year") is not None else None,
        version=str(result.get("version") or "1"),
    )
    reranker = result.get("@search.reranker_score")
    return RetrievedChunk(
        chunk=chunk,
        score=float(result.get("@search.score") or 0.0),
        reranker_score=float(reranker) if reranker is not None else None,
    )
