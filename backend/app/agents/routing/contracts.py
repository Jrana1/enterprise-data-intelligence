"""Typed contracts for the two-level router (implementation: Phase 4).

The routing model (Jev, via TypeSafe's System One API) returns typed decisions with calibrated
confidence. Routing output is advisory: authorization is re-checked by deterministic code before
any specialist agent is dispatched.
"""

from enum import StrEnum
from typing import Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.security.permissions import Department


class DepartmentRoute(StrEnum):
    SALES = "SALES"
    HR = "HR"
    PURCHASING = "PURCHASING"
    MULTI_DEPARTMENT = "MULTI_DEPARTMENT"
    UNKNOWN = "UNKNOWN"


class Capability(StrEnum):
    SQL = "SQL"
    RAG = "RAG"
    ANALYTICS = "ANALYTICS"
    HYBRID = "HYBRID"
    CLARIFICATION = "CLARIFICATION"


class RoutingDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    route: DepartmentRoute
    departments: frozenset[Department] = frozenset()
    capability: Capability
    department_confidence: float = Field(ge=0.0, le=1.0)
    capability_confidence: float = Field(ge=0.0, le=1.0)
    router_source: str = Field(description="Which router produced this, e.g. 'jev' or 'fallback'")

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        n = len(self.departments)
        if self.route is DepartmentRoute.UNKNOWN and n:
            raise ValueError("UNKNOWN route must not list departments")
        if self.route is DepartmentRoute.MULTI_DEPARTMENT and n < 2:
            raise ValueError("MULTI_DEPARTMENT requires at least two departments")
        if self.route not in {DepartmentRoute.UNKNOWN, DepartmentRoute.MULTI_DEPARTMENT} and (
            self.departments != frozenset({Department(self.route.value)})
        ):
            raise ValueError("Single-department route must list exactly that department")
        return self


class RoutingContext(BaseModel):
    """Optional context, e.g. from the dashboard the user is viewing."""

    dashboard_department: Department | None = None
    kpi_id: str | None = None
    filters: dict[str, str] = Field(default_factory=dict)


class Router(Protocol):
    async def route(
        self, question: str, context: RoutingContext | None = None
    ) -> RoutingDecision: ...
