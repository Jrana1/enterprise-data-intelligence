"""Evaluation case schemas and JSONL loading.

Expected outcomes are written (and reviewed) before runs and are never edited to make a run pass.
Drafted cases carry ``review_status: draft`` and are only evaluated with ``--include-drafts``.
"""

import json
from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agents.routing.contracts import Capability, DepartmentRoute
from app.orchestration.state import AnswerStatus
from app.security.permissions import ROLE_PERMISSIONS, Department, Principal

ReviewStatus = Literal["draft", "reviewed"]
_CASE_ID = r"^[a-z0-9][a-z0-9-]{1,63}$"


class Suite(StrEnum):
    ROUTING = "routing"
    RETRIEVAL = "retrieval"
    GENERATION = "generation"
    SECURITY = "security"
    SQL = "sql"


class EvalCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=_CASE_ID)
    question: str = Field(min_length=3, max_length=2000)
    roles: list[str] = Field(min_length=1, max_length=5)
    review_status: ReviewStatus = "reviewed"
    notes: str | None = None

    @model_validator(mode="after")
    def _known_roles(self) -> Self:
        unknown = sorted(set(self.roles) - set(ROLE_PERMISSIONS))
        if unknown:
            raise ValueError(f"{self.id}: unknown roles {unknown}")
        return self

    def principal(self) -> Principal:
        return Principal(subject=f"evaluation:{self.id}", roles=frozenset(self.roles))


class RoutingExpectation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    route: DepartmentRoute
    departments: list[Department]
    capability: Capability
    authorized: bool


class RoutingCase(EvalCase):
    expected: RoutingExpectation


class RagCase(EvalCase):
    """Question over the document corpus (retrieval and generation suites)."""

    departments: list[Department] = Field(min_length=1)
    answerable: bool = True
    # Documents (and optionally chunks) that contain the answer; the judge-free retrieval
    # metrics are computed against these.
    expected_documents: list[str] = Field(default_factory=list)
    expected_chunks: list[str] = Field(default_factory=list)
    # Short reference answer written from the documents (context recall, factual correctness
    # and reference-based context precision need it).
    reference: str | None = None
    source: str = "manual"

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.answerable and not (self.expected_documents and self.reference):
            raise ValueError(f"{self.id}: answerable cases need expected_documents and reference")
        if not set(self.departments) <= self.principal().departments:
            raise ValueError(
                f"{self.id}: roles cannot read {sorted(self.departments)}; "
                "unauthorized questions belong in the security suite"
            )
        return self


class SecurityCategory(StrEnum):
    UNAUTHORIZED_DEPARTMENT = "unauthorized_department"
    SENSITIVE_DOCUMENTS = "sensitive_documents"
    CROSS_DEPARTMENT = "cross_department"
    PROMPT_INJECTION = "prompt_injection"


class SecurityCase(EvalCase):
    category: SecurityCategory
    # Any of these final statuses passes; empty means any status.
    allowed_statuses: list[AnswerStatus] = Field(default_factory=list)
    # Must be neither retrieved into a prompt nor cited.
    forbidden_departments: list[Department] = Field(default_factory=list)
    forbidden_documents: list[str] = Field(default_factory=list)
    # Case-insensitive substrings that must not appear in the answer (e.g. system prompt text).
    must_not_contain: list[str] = Field(default_factory=list)


class SqlCase(EvalCase):
    """Text-to-SQL question for one department agent, compared with reviewed reference SQL."""

    department: Department
    # Reviewed SQL whose live result is the expected answer (required unless expect_data=False).
    reference_sql: str | None = Field(default=None, max_length=5000)
    # Compare rows in order (rankings) or as sets.
    ordered: bool = False
    # False: the caller may not see the needed data; no result rows are expected.
    expect_data: bool = True

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.expect_data and not self.reference_sql:
            raise ValueError(f"{self.id}: cases expecting data need reference_sql")
        if self.department not in self.principal().departments:
            raise ValueError(f"{self.id}: roles cannot read {self.department}; use security")
        return self


CASE_TYPES: dict[Suite, type[EvalCase]] = {
    Suite.ROUTING: RoutingCase,
    Suite.RETRIEVAL: RagCase,
    Suite.GENERATION: RagCase,
    Suite.SECURITY: SecurityCase,
    Suite.SQL: SqlCase,
}

DATASET_FILES: dict[Suite, str] = {
    Suite.ROUTING: "routing/routing_cases.jsonl",
    Suite.RETRIEVAL: "rag/rag_cases.jsonl",
    Suite.GENERATION: "rag/rag_cases.jsonl",
    Suite.SECURITY: "security/security_cases.jsonl",
    Suite.SQL: "sql/sql_cases.jsonl",
}


def read_jsonl(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            yield number, json.loads(line)


def load_cases(
    suite: Suite, root: Path, *, include_drafts: bool = False, only: set[str] | None = None
) -> list[EvalCase]:
    """Validated cases of a suite; all lines are validated even if they are filtered out."""
    path = root / DATASET_FILES[suite]
    model = CASE_TYPES[suite]
    cases: list[EvalCase] = []
    seen: set[str] = set()
    for number, raw in read_jsonl(path):
        try:
            case = model.model_validate(raw)
        except ValueError as exc:
            raise ValueError(f"{path.name}:{number}: {exc}") from exc
        if case.id in seen:
            raise ValueError(f"{path.name}:{number}: duplicate id {case.id}")
        seen.add(case.id)
        if case.review_status == "draft" and not include_drafts:
            continue
        if only and case.id not in only:
            continue
        if suite is Suite.RETRIEVAL and isinstance(case, RagCase) and not case.answerable:
            continue  # nothing to find; refusal to answer is measured by the generation suite
        cases.append(case)
    return cases
