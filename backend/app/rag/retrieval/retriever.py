"""Department-scoped retrieval with authorization enforced at this boundary.

The orchestrator already checked authorization, but retrieval is a trust boundary of its own:
the department and the caller's document permissions are re-checked here, pushed into the search
filter (pre-filtering in the index), and every returned chunk is verified again before it can
reach a prompt.
"""

import logging
from collections.abc import Iterable, Sequence
from typing import Protocol

from app.rag.models import RetrievedChunk
from app.rag.vector_store.azure_search import DOCUMENT_PERMISSIONS
from app.security.permissions import Department, Permission, Principal

logger = logging.getLogger(__name__)

DEPARTMENT_DOCUMENT_PERMISSIONS: dict[Department, frozenset[Permission]] = {
    Department.SALES: frozenset({Permission.SALES_READ}),
    Department.HR: frozenset({Permission.HR_READ, Permission.HR_SENSITIVE_READ}),
    Department.PURCHASING: frozenset({Permission.PURCHASING_READ}),
}


class RetrievalDeniedError(PermissionError):
    """The caller may not read documents of the requested department."""


class QueryEmbedder(Protocol):
    async def embed_query(self, text: str) -> list[float]: ...


class DocumentSearch(Protocol):
    async def search(
        self,
        query: str,
        vector: Sequence[float],
        *,
        departments: Iterable[Department],
        permissions: Iterable[Permission],
        top_k: int | None = None,
        since_year: int | None = None,
    ) -> list[RetrievedChunk]: ...


class DepartmentRetriever:
    def __init__(self, embedder: QueryEmbedder, search: DocumentSearch, top_k: int) -> None:
        self._embedder = embedder
        self._search = search
        self._top_k = top_k

    async def retrieve(
        self,
        query: str,
        department: Department,
        principal: Principal,
        *,
        since_year: int | None = None,
    ) -> list[RetrievedChunk]:
        if department not in principal.departments:
            raise RetrievalDeniedError(f"no read access to {department} documents")
        permissions = principal.permissions & DOCUMENT_PERMISSIONS
        department_permissions = DEPARTMENT_DOCUMENT_PERMISSIONS[department] & permissions
        vector = await self._embedder.embed_query(query)
        results = await self._search.search(
            query,
            vector,
            departments={department},
            permissions=permissions,
            top_k=self._top_k,
            since_year=since_year,
        )
        # The permission must also belong to the department, which protects against index
        # entries written outside the validated ingestion path.
        allowed = [
            r
            for r in results
            if r.chunk.department is department
            and r.chunk.required_permission in department_permissions
        ]
        if len(allowed) != len(results):
            # Should be impossible with the index filter; never let such a chunk through.
            logger.error(
                "Search returned chunks outside the access filter",
                extra={"department": department.value, "dropped": len(results) - len(allowed)},
            )
        return allowed
