from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.analytics.overview import OverviewService
from app.dashboards import hr, purchasing, sales
from app.dashboards.common import DashboardAccessDeniedError
from app.dashboards.hr import HrDashboardService, build_hires_by_year, build_pay
from app.dashboards.purchasing import PurchasingDashboardService
from app.database.executor import QueryExecutionError, check_read_only
from app.security.permissions import Department, Principal
from tests.unit.test_sales_dashboard import FakeExecutor
from tests.unit.test_sales_dashboard import _executor as sales_rows


def principal(*roles: str) -> Principal:
    return Principal(subject="u", roles=frozenset(roles))


HR_ROWS = {
    hr._AS_OF_SQL: [{"as_of": date(2013, 11, 14)}],
    hr._KPI_SQL: [
        {
            "headcount": 290,
            "departments": 16,
            "average_tenure_years": 4.4894,
            "salaried": 52,
            "new_hires": 3,
            "previous_new_hires": 4,
        }
    ],
    hr._DEPARTMENT_SQL: [
        {
            "department_id": 7,
            "department": "Production",
            "department_group": "Manufacturing",
            "headcount": 179,
            "average_tenure_years": 4.7,
        },
        {
            "department_id": 8,
            "department": "Production Control",
            "department_group": "Manufacturing",
            "headcount": 6,
            "average_tenure_years": 4.1,
        },
        {
            "department_id": 3,
            "department": "Sales",
            "department_group": "Sales and Marketing",
            "headcount": 18,
            "average_tenure_years": 3.2,
        },
    ],
    hr._HIRES_SQL: [{"hire_year": 2008, "hires": 74}, {"hire_year": 2010, "hires": 38}],
    hr._SHIFT_SQL: [{"shift": "Day", "headcount": 176}],
    hr._PAY_SQL: [
        {"department_id": 7, "department": "Production", "headcount": 179, "average_rate": 14.149},
        {"department_id": 16, "department": "Executive", "headcount": 2, "average_rate": 90.0},
    ],
    hr._GENDER_SQL: [{"gender": "Male", "headcount": 206}, {"gender": "Female", "headcount": 84}],
}

PURCHASING_ROWS = {
    purchasing._DATA_BOUNDS_SQL: [{"data_start": date(2011, 4, 16), "data_end": date(2014, 9, 22)}],
    purchasing._KPI_SQL: [
        {
            "period": "current",
            "spend": Decimal("48415514.5815"),
            "orders": 2987,
            "vendors": 86,
            "received": Decimal(1000),
            "rejected": Decimal(11),
        },
        {
            "period": "previous",
            "spend": Decimal(100),
            "orders": 2,
            "vendors": 2,
            "received": Decimal(100),
            "rejected": Decimal(2),
        },
    ],
    purchasing._MONTHLY_SQL: [
        {"order_year": 2014, "order_month": 9, "spend": Decimal(10), "orders": 1}
    ],
    purchasing._STATUS_SQL: [
        {"status": 3, "orders": 29, "value": Decimal(5)},
        {"status": 4, "orders": 2751, "value": Decimal(7)},
        {"status": 9, "orders": 1, "value": Decimal(1)},
    ],
}


# --- HR ----------------------------------------------------------------------------------------


async def test_hr_summary_without_sensitive_permission_never_queries_pay_or_gender():
    executor = FakeExecutor(HR_ROWS)
    dashboard = await HrDashboardService(executor).summary(principal("hr_analyst"))
    assert dashboard.sensitive is None
    assert dashboard.sensitive_access is False
    executed = [stmt for stmt, _ in executor.calls]
    assert hr._PAY_SQL not in executed
    assert hr._GENDER_SQL not in executed


async def test_hr_summary_kpis_groups_and_hiring_series():
    dashboard = await HrDashboardService(FakeExecutor(HR_ROWS)).summary(principal("hr_analyst"))
    kpis = {k.id: k for k in dashboard.kpis}
    assert kpis["headcount"].value == 290
    assert kpis["average_tenure"].value == 4.5
    assert kpis["average_tenure"].unit == "years"
    assert kpis["salaried_share"].value == pytest.approx(0.1793)
    assert kpis["new_hires"].previous_value == 4
    assert kpis["headcount"].previous_value is None
    assert [(g.department_group, g.headcount) for g in dashboard.by_group] == [
        ("Manufacturing", 185),
        ("Sales and Marketing", 18),
    ]
    assert [(y.year, y.hires) for y in dashboard.hires_by_year] == [
        (2008, 74),
        (2009, 0),
        (2010, 38),
    ]


async def test_hr_manager_gets_sensitive_insights_with_small_groups_suppressed():
    executor = FakeExecutor(HR_ROWS)
    dashboard = await HrDashboardService(executor).summary(principal("hr_manager"), department_id=7)
    assert dashboard.sensitive is not None
    pay = {p.department: p for p in dashboard.sensitive.pay_by_department}
    assert pay["Production"].average_hourly_rate == 14.15
    assert pay["Executive"].average_hourly_rate is None
    assert pay["Executive"].suppressed is True
    assert dashboard.sensitive.gender_suppressed is False
    for statement, params in executor.calls:
        if statement is hr._GENDER_SQL:
            assert params["department_id"] is None
        elif params:
            assert params["department_id"] == 7


async def test_gender_split_is_company_wide_and_suppresses_missing_categories():
    rows = dict(HR_ROWS)
    # A single-gender result (e.g. one department) must not reveal everyone's gender.
    rows[hr._GENDER_SQL] = [{"gender": "Male", "headcount": 6}]
    dashboard = await HrDashboardService(FakeExecutor(rows)).summary(
        principal("hr_manager"), department_id=8
    )
    assert dashboard.sensitive is not None
    assert dashboard.sensitive.gender_split == []
    assert dashboard.sensitive.gender_suppressed is True


async def test_gender_split_is_suppressed_when_any_group_is_small():
    rows = dict(HR_ROWS)
    rows[hr._GENDER_SQL] = [
        {"gender": "Male", "headcount": 5},
        {"gender": "Female", "headcount": 1},
    ]
    dashboard = await HrDashboardService(FakeExecutor(rows)).summary(principal("hr_manager"))
    assert dashboard.sensitive is not None
    assert dashboard.sensitive.gender_split == []
    assert dashboard.sensitive.gender_suppressed is True


def test_pay_suppression_threshold_is_exclusive_of_min_group_size():
    pay = build_pay(
        [
            {"department_id": 1, "department": "A", "headcount": 4, "average_rate": 10},
            {"department_id": 2, "department": "B", "headcount": 5, "average_rate": 10},
        ]
    )
    assert [p.suppressed for p in pay] == [True, False]


def test_hires_series_is_empty_without_rows():
    assert build_hires_by_year([]) == []


# --- Purchasing --------------------------------------------------------------------------------


async def test_purchasing_summary_kpis_and_rejection_rate_direction():
    executor = FakeExecutor(PURCHASING_ROWS)
    dashboard = await PurchasingDashboardService(executor).summary(
        principal("purchasing_analyst"), vendor_id=1492, category_id=2
    )
    assert (dashboard.period.start, dashboard.period.end) == (date(2013, 10, 1), date(2014, 9, 22))
    kpis = {k.id: k for k in dashboard.kpis}
    assert kpis["spend"].value == 48415514.58
    assert kpis["average_order_value"].value == 16208.74
    assert kpis["rejection_rate"].value == 0.011
    assert kpis["rejection_rate"].previous_value == 0.02
    assert kpis["rejection_rate"].higher_is_better is False
    assert kpis["spend"].higher_is_better is None
    assert [s.status for s in dashboard.by_status] == ["Rejected", "Complete", "Unknown"]
    kpi_params = next(p for stmt, p in executor.calls if stmt is purchasing._KPI_SQL)
    assert kpi_params["vendor_id"] == 1492
    assert kpi_params["category_id"] == 2


def test_purchasing_spend_queries_exclude_rejected_orders_but_status_includes_them():
    for statement in (
        purchasing._KPI_SQL,
        purchasing._MONTHLY_SQL,
        purchasing._VENDOR_SQL,
        purchasing._CATEGORY_SQL,
        purchasing._SHIP_METHOD_SQL,
    ):
        assert "h.Status <> 3" in statement.text
    assert "h.Status <> 3" not in purchasing._STATUS_SQL.text


# --- Shared security properties ----------------------------------------------------------------


@pytest.mark.parametrize("module", [hr, purchasing])
def test_department_queries_pass_the_read_only_guard_and_avoid_pii_tables(module):
    statements = [
        value
        for name, value in vars(module).items()
        if name.endswith("_SQL") and hasattr(value, "text")
    ]
    assert statements
    for statement in statements:
        check_read_only(statement.text)
        assert "PERSON." not in statement.text.upper()
        for column in ("NationalIDNumber", "LoginID", "BirthDate", "MaritalStatus"):
            assert column not in statement.text
        # Query hints belong at the very end of a statement, never inside it.
        assert "RECOMPILE" not in statement.text.rstrip().removesuffix("OPTION (RECOMPILE)")


@pytest.mark.parametrize(
    ("service", "roles"),
    [
        (HrDashboardService, {"sales_analyst"}),
        (HrDashboardService, {"purchasing_analyst"}),
        (PurchasingDashboardService, {"hr_manager"}),
        (PurchasingDashboardService, {"sales_analyst", "platform_admin"}),
    ],
)
async def test_department_services_recheck_permissions(service, roles):
    executor = FakeExecutor({})
    with pytest.raises(DashboardAccessDeniedError):
        await service(executor).summary(principal(*roles))
    with pytest.raises(DashboardAccessDeniedError):
        await service(executor).overview(principal(*roles))
    assert executor.calls == []


# --- Overview ----------------------------------------------------------------------------------


def _all_rows() -> dict[Any, Any]:
    return {**sales_rows()._rows, **HR_ROWS, **PURCHASING_ROWS}


@pytest.mark.parametrize(
    ("roles", "titles"),
    [
        ({"sales_analyst"}, ["Sales"]),
        ({"hr_analyst"}, ["Human Resources"]),
        ({"sales_analyst", "purchasing_analyst"}, ["Sales", "Purchasing"]),
        ({"executive"}, ["Sales", "Purchasing", "Human Resources"]),
    ],
)
async def test_overview_only_contains_departments_the_principal_may_read(roles, titles):
    dashboard = await OverviewService(FakeExecutor(_all_rows())).overview(principal(*roles))
    assert [d.title for d in dashboard.departments] == titles


async def test_overview_comparison_requires_cross_department_permission():
    executor = FakeExecutor(_all_rows())
    two_roles = await OverviewService(executor).overview(
        principal("sales_analyst", "purchasing_analyst")
    )
    assert two_roles.comparison is None
    assert two_roles.comparison_unavailable_reason == "not_permitted"

    executive = await OverviewService(FakeExecutor(_all_rows())).overview(principal("executive"))
    assert executive.comparison is not None
    assert executive.comparison_unavailable_reason is None
    # Window ends at the earlier of both data sets (sales: 2014-06-30, purchasing: 2014-09-22).
    assert (executive.comparison.period.start, executive.comparison.period.end) == (
        date(2013, 7, 1),
        date(2014, 6, 30),
    )
    assert len(executive.comparison.points) == 12


async def test_overview_comparison_uses_both_series_for_the_same_months():
    rows = _all_rows()
    rows[purchasing._MONTHLY_SQL] = [
        {"order_year": 2014, "order_month": 6, "spend": Decimal(123), "orders": 1}
    ]
    dashboard = await OverviewService(FakeExecutor(rows)).overview(principal("executive"))
    assert dashboard.comparison is not None
    last = dashboard.comparison.points[-1]
    assert (last.month, last.sales_revenue, last.purchasing_spend) == ("2014-06", 400.0, 123.0)


class FailingExecutor(FakeExecutor):
    """Raises a data error for selected statements, like a missing table or empty database."""

    def __init__(self, rows, failing):
        super().__init__(rows)
        self._failing = failing

    async def fetch_all(self, statement, params=None, *, max_rows=None):
        if statement in self._failing:
            raise QueryExecutionError("Query failed")
        return await super().fetch_all(statement, params, max_rows=max_rows)


async def test_overview_returns_remaining_departments_when_one_fails():
    executor = FailingExecutor(_all_rows(), {hr._AS_OF_SQL})
    dashboard = await OverviewService(executor).overview(principal("executive"))
    assert [d.title for d in dashboard.departments] == ["Sales", "Purchasing"]
    assert dashboard.unavailable_departments == [Department.HR]
    assert dashboard.comparison is not None


async def test_overview_raises_when_every_department_fails():
    executor = FailingExecutor(_all_rows(), {sales._DATA_BOUNDS_SQL})
    with pytest.raises(QueryExecutionError):
        await OverviewService(executor).overview(principal("sales_analyst"))


async def test_overview_reports_failed_comparison_without_failing_sections():
    executor = FailingExecutor(_all_rows(), {purchasing._MONTHLY_SQL})
    dashboard = await OverviewService(executor).overview(principal("executive"))
    assert dashboard.comparison is None
    assert dashboard.comparison_unavailable_reason == "unavailable"
    assert [d.title for d in dashboard.departments] == ["Sales", "Human Resources"]


@pytest.mark.parametrize(
    ("roles", "reason"),
    [
        ({"sales_analyst", "hr_analyst"}, "not_applicable"),
        ({"hr_analyst"}, "not_applicable"),
        ({"sales_analyst", "purchasing_analyst"}, "not_permitted"),
        ({"executive"}, None),
    ],
)
async def test_overview_comparison_reason_distinguishes_permission_from_scope(roles, reason):
    dashboard = await OverviewService(FakeExecutor(_all_rows())).overview(principal(*roles))
    assert dashboard.comparison_unavailable_reason == reason


async def test_overview_comparison_starts_when_both_data_sets_have_data():
    rows = _all_rows()
    rows[sales._DATA_BOUNDS_SQL] = [
        {"data_start": date(2014, 3, 15), "data_end": date(2014, 6, 30)}
    ]
    dashboard = await OverviewService(FakeExecutor(rows)).overview(principal("executive"))
    assert dashboard.comparison is not None
    assert dashboard.comparison.period.start == date(2014, 3, 15)
    assert [p.month for p in dashboard.comparison.points] == [
        "2014-03",
        "2014-04",
        "2014-05",
        "2014-06",
    ]
