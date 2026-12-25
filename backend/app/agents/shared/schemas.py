"""Typed results exchanged between department agents and the orchestrator."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.security.permissions import Department, Permission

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


class ChartSpec(BaseModel):
    """A chart over a query result, chosen by the SQL agent and rendered by the frontend."""

    model_config = ConfigDict(frozen=True)

    type: Literal["bar", "line", "pie", "scatter"]
    x: str = Field(min_length=1, max_length=128, description="Result column for the x axis")
    y: list[str] = Field(min_length=1, max_length=4, description="Numeric result columns")
    title: str = Field(default="", max_length=200)


class SqlData(BaseModel):
    """Database values behind an answer: the result table, its chart and the executed SQL.

    ``sql`` is removed by the service for callers without ``sql:view``. ``required_permission``
    (the weakest permission under which the SQL validates) is internal and never sent.
    """

    model_config = ConfigDict(frozen=True)

    ref: str = Field(description="Marker of this result, e.g. 'D1'")
    department: Department
    columns: list[str]
    rows: list[list[str | int | float | bool | None]]
    row_count: int = Field(ge=0)
    truncated: bool = False
    tables: list[str] = Field(default_factory=list)
    chart: ChartSpec | None = None
    sql: str | None = None
    required_permission: Permission | None = None


class DepartmentResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    department: Department
    status: AgentStatus
    # documents = RAG agent (citations), database = Text-to-SQL agent (data).
    source: Literal["documents", "database"] = "documents"
    answer: str = ""
    citations: list[Citation] = Field(default_factory=list)
    data: list[SqlData] = Field(default_factory=list)
    retrieval_attempts: int = 0
    queries: list[str] = Field(default_factory=list)
    error_code: str | None = None
    # Retrieved passages removed by Prompt Shields (injected instructions).
    withheld_passages: int = Field(default=0, ge=0)
    # Full text of the cited passages by ref, for the groundedness check. Cleared from the
    # conversation state by the output guard; never sent to the client.
    evidence: dict[str, str] = Field(default_factory=dict)
