"""Typed results exchanged between department agents and the orchestrator."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.security.permissions import Department

DEPARTMENT_NAMES: dict[Department, str] = {
    Department.SALES: "Sales",
    Department.HR: "Human Resources",
    Department.PURCHASING: "Purchasing",
}

CITATION_PREFIX: dict[Department, str] = {
    Department.SALES: "S",
    Department.HR: "H",
    Department.PURCHASING: "P",
}


class AgentStatus(StrEnum):
    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    FAILED = "failed"


class Citation(BaseModel):
    """A source the answer relies on. Only chunks that were actually retrieved can be cited."""

    model_config = ConfigDict(frozen=True)

    ref: str = Field(description="Marker used in the answer text, e.g. 'S1'")
    chunk_id: str
    document_id: str
    title: str
    section: str = ""
    department: Department
    source_url: str | None = None
    synthetic: bool = False
    snippet: str = Field(default="", max_length=400)


class DepartmentResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    department: Department
    status: AgentStatus
    answer: str = ""
    citations: list[Citation] = Field(default_factory=list)
    retrieval_attempts: int = 0
    queries: list[str] = Field(default_factory=list)
    error_code: str | None = None
