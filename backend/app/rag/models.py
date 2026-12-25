"""Typed records shared by ingestion, the vector store and retrieval."""

import hashlib
import re
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.security.permissions import DEPARTMENT_READ_PERMISSION, Department, Permission

_DOCUMENT_ID = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"


class DocumentMetadata(BaseModel):
    """Metadata of one source document; decides who may ever see its chunks."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    document_id: str = Field(pattern=_DOCUMENT_ID)
    title: str = Field(min_length=1, max_length=500)
    department: Department
    required_permission: Permission
    file: str = Field(min_length=1, max_length=500)
    source_url: HttpUrl | None = None
    licence: str | None = None
    synthetic: bool = False
    version: str = "1"
    # Year the document refers to (filing, publication or contract date); None = not dated.
    # Derived from the title/file name when not given (see document_year).
    year: int | None = Field(default=None, ge=1900, le=2100)

    @model_validator(mode="after")
    def _permission_matches_department(self) -> Self:
        # A document is readable only by holders of its department's read permission (or the
        # stricter sensitive permission for HR). Anything else is a metadata error.
        allowed = {DEPARTMENT_READ_PERMISSION[self.department]}
        if self.department is Department.HR:
            allowed.add(Permission.HR_SENSITIVE_READ)
        if self.required_permission not in allowed:
            raise ValueError(
                f"{self.document_id}: permission {self.required_permission} does not belong to "
                f"department {self.department}"
            )
        return self


class Chunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: str
    document_id: str
    chunk_index: int = Field(ge=0)
    title: str
    section: str = ""
    content: str = Field(min_length=1)
    department: Department
    required_permission: Permission
    source_url: str | None = None
    synthetic: bool = False
    year: int | None = None
    version: str = "1"


class RetrievedChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk: Chunk
    score: float
    reranker_score: float | None = None


# "filed 2025-03-27" (SEC filings) or "_20190822_" (CUAD contract file names).
_ISO_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})-[01]\d-[0-3]\d(?!\d)")
_COMPACT_DATE = re.compile(r"(?<![0-9])((?:19|20)\d{2})[01]\d[0-3]\d(?![0-9])")


def document_year(metadata: DocumentMetadata) -> int | None:
    """The explicit year, else the first date in the title or file name."""
    if metadata.year is not None:
        return metadata.year
    for text in (metadata.title, metadata.file):
        for pattern in (_ISO_DATE, _COMPACT_DATE):
            match = pattern.search(text)
            if match:
                return int(match.group(1))
    return None


def chunk_id(document_id: str, version: str, index: int) -> str:
    """Deterministic so re-ingesting a document overwrites its chunks instead of duplicating."""
    return hashlib.sha256(f"{document_id}:{version}:{index}".encode()).hexdigest()


def safe_document_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")[:128] or "document"
