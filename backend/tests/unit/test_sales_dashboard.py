from datetime import date
from decimal import Decimal

import pytest

from app.dashboards import sales
from app.dashboards.sales import (
    DashboardAccessDeniedError,
    SalesDashboardService,
    build_kpis,
    build_monthly,
    default_period,
    previous_period,
)
from app.database.executor import QueryResult, check_read_only
from app.security.permissions import Principal

SALES_USER = Principal(subject="s1", roles=frozenset({"sales_analyst"}))


class FakeExecutor:
    """Returns canned rows per statement and records the parameters it was called with."""

    def __init__(self, rows_by_statement):
        self._rows = rows_by_statement
        self.calls = []

    async def fetch_all(self, statement, params=None, *, max_rows=None):
        self.calls.append((statement, dict(params or {})))
        return QueryResult(rows=self._rows.get(statement, []), truncated=False)


def _executor() -> FakeExecutor:
    return FakeExecutor(
        {
            sales._DATA_BOUNDS_SQL: [
                {"data_start": date(2011, 5, 31), "data_end": date(2014, 6, 30)}
            ],
            sales._KPI_SQL: [
                {
                    "period": "current",
                    "revenue": Decimal("1000.005"),
                    "orders": 4,
                    "units": 10,
                    "customers": 3,
                },
                {
                    "period": "previous",
                    "revenue": Decimal(500),
                    "orders": 2,
                    "units": 5,
                    "customers": 2,
                },
            ],
            sales._MONTHLY_SQL: [
                {"order_year": 2014, "order_month": 6, "revenue": Decimal(400), "orders": 1}
            ],
            sales._TERRITORY_SQL: [
                {
                    "territory_id": 4,
                    "territory": "Southwest",
                    "territory_group": "North America",
                    "revenue": Decimal(1000),
                    "orders": 4,
                }
            ],
            sales._CATEGORY_SQL: [
                {"category_id": 1, "category": "Bikes", "revenue": Decimal(1000), "units": 10}
            ],
            sales._CHANNEL_SQL: [
                {"online": True, "revenue": Decimal(300), "orders": 3},
                {"online": False, "revenue": Decimal(700), "orders": 1},
            ],
            sales._TOP_PRODUCTS_SQL: [
                {
                    "product_id": 782,
                    "product": "Mountain-200 Black, 38",
                    "category": "Bikes",
                    "revenue": Decimal(1000),
                    "units": 10,
                }
            ],
        }
    )


def test_default_period_is_last_twelve_calendar_months_up_to_latest_order():
    assert default_period(date(2014, 6, 30)) == (date(2013, 7, 1), date(2014, 6, 30))
    assert default_period(date(2014, 12, 15)) == (date(2014, 1, 1), date(2014, 12, 15))


def test_previous_period_has_equal_length_and_ends_the_day_before():
    previous = previous_period(date(2014, 1, 1), date(2014, 1, 31))
    assert (previous.start, previous.end) == (date(2013, 12, 1), date(2013, 12, 31))


def test_kpis_compute_average_order_value_and_previous_values():
    kpis = {k.id: k for k in build_kpis(_executor()._rows[sales._KPI_SQL])}
    assert kpis["revenue"].value == 1000.01
    assert kpis["average_order_value"].value == 250.0
    assert kpis["average_order_value"].previous_value == 250.0
    assert kpis["customers"].previous_value == 2
    assert all(k.definition for k in kpis.values())


def test_kpis_without_data_are_zero_and_have_no_previous_value():
    kpis = build_kpis([])
    assert {k.value for k in kpis} == {0.0}
    assert all(k.previous_value is None for k in kpis)


def test_monthly_series_includes_months_without_orders_as_zero():
    points = build_monthly(
        [{"order_year": 2014, "order_month": 2, "revenue": Decimal(10), "orders": 1}],
        date(2013, 12, 15),
        date(2014, 2, 1),
    )
    assert [(p.month, p.revenue) for p in points] == [
        ("2013-12", 0.0),
        ("2014-01", 0.0),
        ("2014-02", 10.0),
    ]


async def test_summary_defaults_period_and_passes_filters_as_bound_parameters():
    executor = _executor()
    dashboard = await SalesDashboardService(executor).summary(
        SALES_USER, territory_id=4, category_id=1
    )
    assert (dashboard.period.start, dashboard.period.end) == (date(2013, 7, 1), date(2014, 6, 30))
    kpi_params = next(params for stmt, params in executor.calls if stmt is sales._KPI_SQL)
    assert kpi_params == {
        "start": date(2013, 7, 1),
        "end_exclusive": date(2014, 7, 1),
        "previous_start": date(2012, 7, 1),
        "territory_id": 4,
        "category_id": 1,
    }
    assert [c.channel for c in dashboard.by_channel] == ["Online", "Reseller"]
    assert dashboard.top_products[0].product_id == 782
    assert len(dashboard.monthly) == 12


async def test_summary_with_explicit_period_does_not_query_data_bounds():
    executor = _executor()
    await SalesDashboardService(executor).summary(
        SALES_USER, start=date(2014, 1, 1), end=date(2014, 1, 31)
    )
    assert sales._DATA_BOUNDS_SQL not in [stmt for stmt, _ in executor.calls]


@pytest.mark.parametrize("roles", [set(), {"hr_analyst"}, {"purchasing_analyst", "platform_admin"}])
async def test_service_rechecks_sales_permission(roles):
    executor = _executor()
    principal = Principal(subject="x", roles=frozenset(roles))
    with pytest.raises(DashboardAccessDeniedError):
        await SalesDashboardService(executor).summary(principal)
    with pytest.raises(DashboardAccessDeniedError):
        await SalesDashboardService(executor).filter_options(principal)
    assert executor.calls == []


def test_all_dashboard_queries_pass_the_read_only_guard_and_avoid_pii_tables():
    statements = [
        value
        for name, value in vars(sales).items()
        if name.endswith("_SQL") and hasattr(value, "text")
    ]
    assert len(statements) == 9
    for statement in statements:
        check_read_only(statement.text)
        assert "PERSON." not in statement.text.upper()
