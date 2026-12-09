import pytest
from pydantic import ValidationError

from app.agents.routing.contracts import Capability, DepartmentRoute, RoutingDecision
from app.security.permissions import Department


def decision(route, departments):
    return RoutingDecision(
        route=route,
        departments=frozenset(departments),
        capability=Capability.SQL,
        department_confidence=0.9,
        capability_confidence=0.9,
        router_source="test",
    )


@pytest.mark.parametrize(
    ("route", "departments"),
    [
        (DepartmentRoute.SALES, {Department.SALES}),
        (DepartmentRoute.MULTI_DEPARTMENT, {Department.SALES, Department.PURCHASING}),
        (DepartmentRoute.UNKNOWN, set()),
    ],
)
def test_consistent_decisions_accepted(route, departments):
    assert decision(route, departments).route is route


@pytest.mark.parametrize(
    ("route", "departments"),
    [
        (DepartmentRoute.SALES, {Department.HR}),
        (DepartmentRoute.SALES, {Department.SALES, Department.HR}),
        (DepartmentRoute.MULTI_DEPARTMENT, {Department.SALES}),
        (DepartmentRoute.UNKNOWN, {Department.HR}),
    ],
)
def test_inconsistent_decisions_rejected(route, departments):
    with pytest.raises(ValidationError):
        decision(route, departments)
