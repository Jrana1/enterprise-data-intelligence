import pytest

from app.security.permissions import Department, Principal


def principal(*roles: str) -> Principal:
    return Principal(subject="s", roles=frozenset(roles))


@pytest.mark.parametrize(
    ("roles", "departments", "allowed"),
    [
        (("sales_analyst",), {Department.SALES}, True),
        (("sales_analyst",), {Department.HR}, False),
        (("hr_analyst", "purchasing_analyst"), {Department.HR}, True),
        # Holding two department roles does not imply cross-department aggregation.
        (("sales_analyst", "purchasing_analyst"), {Department.SALES, Department.PURCHASING}, False),
        (("executive",), {Department.SALES, Department.PURCHASING}, True),
        (("platform_admin", "knowledge_admin"), {Department.SALES}, False),
        (("executive",), set(), False),
    ],
)
def test_department_access(roles, departments, allowed):
    assert principal(*roles).can_access_departments(departments) is allowed
