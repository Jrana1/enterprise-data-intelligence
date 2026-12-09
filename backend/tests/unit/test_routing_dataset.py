import json
from pathlib import Path

import pytest

from app.agents.routing.contracts import DepartmentRoute, RoutingDecision
from app.security.permissions import Principal

DATASET = Path(__file__).resolve().parents[3] / "evaluation" / "routing" / "routing_cases.jsonl"
CASES = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line]


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_routing_case_is_consistent_with_contracts_and_rbac(case):
    expected = case["expected"]
    decision = RoutingDecision(
        route=expected["route"],
        departments=frozenset(expected["departments"]),
        capability=expected["capability"],
        department_confidence=1.0,
        capability_confidence=1.0,
        router_source="dataset",
    )
    if decision.route is DepartmentRoute.UNKNOWN:
        return
    principal = Principal(subject=case["id"], roles=frozenset(case["roles"]))
    assert principal.can_access_departments(decision.departments) is expected["authorized"]
