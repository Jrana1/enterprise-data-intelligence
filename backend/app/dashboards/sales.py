"""Sales dashboard: KPI definitions and parameterized queries over AdventureWorks.

Revenue is defined from order lines (``Sales.SalesOrderDetail.LineTotal``) so that the product
category filter and every breakdown add up to the same total. Only objects allowed for the Sales
department in ``docs/architecture/security.md`` are queried; no customer PII is read.
"""

import asyncio
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import text

from app.dashboards import common
from app.dashboards.common import (
    CURRENCY,
    DATA_SOURCE,
    RECOMPILE,
    DashboardAccessDeniedError,
    DateRange,
    DepartmentOverview,
    Kpi,
    KpiDefinition,
    NoDataError,
    TrendPoint,
    as_date,
    authorize,
    default_period,
    iter_months,
    money,
    month_key,
    previous_period,
    rows_by_month,
)
from app.database.executor import SqlExecutor
from app.security.permissions import Department, Permission, Principal

__all__ = ["DashboardAccessDeniedError", "NoSalesDataError", "default_period", "previous_period"]

TOP_PRODUCTS = 10


class NoSalesDataError(NoDataError):
    """The database contains no sales orders, so no default period can be derived."""


class MonthlySales(BaseModel):
    month: str  # ISO year-month, e.g. "2014-06"
    revenue: float
    orders: int


class TerritorySales(BaseModel):
    territory_id: int
    territory: str
    territory_group: str
    revenue: float
    orders: int


class CategorySales(BaseModel):
    category_id: int | None
    category: str
    revenue: float
    units: int


class ChannelSales(BaseModel):
    channel: Literal["Online", "Reseller"]
    revenue: float
    orders: int


class ProductSales(BaseModel):
    product_id: int
    product: str
    category: str
    revenue: float
    units: int


class AppliedFilters(BaseModel):
    territory_id: int | None
    category_id: int | None


class SalesDashboard(BaseModel):
    period: DateRange
    previous_period: DateRange
    filters: AppliedFilters
    currency: str
    kpis: list[Kpi]
    monthly: list[MonthlySales]
    by_territory: list[TerritorySales]
    by_category: list[CategorySales]
    by_channel: list[ChannelSales]
    top_products: list[ProductSales]
    data_source: str
    generated_at: datetime


class TerritoryOption(BaseModel):
    id: int
    name: str
    territory_group: str


class CategoryOption(BaseModel):
    id: int
    name: str


class SalesFilterOptions(BaseModel):
    territories: list[TerritoryOption]
    categories: list[CategoryOption]
    data_start: date
    data_end: date
    data_source: str


_KPI_DEFINITIONS: Mapping[str, KpiDefinition] = {
    "revenue": KpiDefinition(
        label="Revenue",
        unit="USD",
        definition="Sum of order line totals (unit price x quantity, less discounts), excluding "
        "tax and freight, for orders dated in the selected period.",
    ),
    "orders": KpiDefinition(
        label="Orders",
        unit="count",
        definition="Number of distinct sales orders with at least one line matching the filters.",
    ),
    "average_order_value": KpiDefinition(
        label="Average order value", unit="USD", definition="Revenue divided by orders."
    ),
    "units": KpiDefinition(
        label="Units sold",
        unit="count",
        definition="Sum of ordered quantities on matching order lines.",
    ),
    "customers": KpiDefinition(
        label="Active customers",
        unit="count",
        definition="Distinct customers who placed at least one matching order.",
    ),
}
_OVERVIEW_KPIS = ("revenue", "orders", "average_order_value")

# Static SQL only: user input is always passed as bound parameters. CAST(... AS int) gives the
# optional filters a type so "IS NULL" works when the parameter is not supplied.
_FROM = """
FROM Sales.SalesOrderHeader AS h
JOIN Sales.SalesOrderDetail AS d ON d.SalesOrderID = h.SalesOrderID
JOIN Production.Product AS p ON p.ProductID = d.ProductID
LEFT JOIN Production.ProductSubcategory AS sc ON sc.ProductSubcategoryID = p.ProductSubcategoryID
LEFT JOIN Production.ProductCategory AS c ON c.ProductCategoryID = sc.ProductCategoryID
"""
_OPTIONAL_FILTERS = """
  AND (CAST(:territory_id AS int) IS NULL OR h.TerritoryID = :territory_id)
  AND (CAST(:category_id AS int) IS NULL OR c.ProductCategoryID = :category_id)
"""
_CURRENT_PERIOD = "WHERE h.OrderDate >= :start AND h.OrderDate < :end_exclusive" + _OPTIONAL_FILTERS

_KPI_SQL = text(
    # Order lines are aggregated per order first: far cheaper than DISTINCT counts over all lines.
    """
SELECT o.period,
       SUM(o.revenue) AS revenue,
       COUNT(*) AS orders,
       SUM(o.units) AS units,
       COUNT(DISTINCT o.CustomerID) AS customers
FROM (
  SELECT CASE WHEN h.OrderDate >= :start THEN 'current' ELSE 'previous' END AS period,
         h.SalesOrderID, h.CustomerID, SUM(d.LineTotal) AS revenue, SUM(d.OrderQty) AS units
"""
    + _FROM
    + "WHERE h.OrderDate >= :previous_start AND h.OrderDate < :end_exclusive"
    + _OPTIONAL_FILTERS
    + """
  GROUP BY h.SalesOrderID, h.CustomerID, h.OrderDate
) AS o
GROUP BY o.period
"""
    + RECOMPILE
)

_MONTHLY_SQL = text(
    """
SELECT YEAR(h.OrderDate) AS order_year, MONTH(h.OrderDate) AS order_month,
       SUM(d.LineTotal) AS revenue, COUNT(DISTINCT h.SalesOrderID) AS orders
"""
    + _FROM
    + _CURRENT_PERIOD
    + """
GROUP BY YEAR(h.OrderDate), MONTH(h.OrderDate)
ORDER BY order_year, order_month
"""
    + RECOMPILE
)

_TERRITORY_SQL = text(
    """
SELECT t.TerritoryID AS territory_id, t.Name AS territory, t.[Group] AS territory_group,
       SUM(d.LineTotal) AS revenue, COUNT(DISTINCT h.SalesOrderID) AS orders
"""
    + _FROM
    + "JOIN Sales.SalesTerritory AS t ON t.TerritoryID = h.TerritoryID\n"
    + _CURRENT_PERIOD
    + """
GROUP BY t.TerritoryID, t.Name, t.[Group]
ORDER BY revenue DESC
"""
    + RECOMPILE
)

_CATEGORY_SQL = text(
    """
SELECT c.ProductCategoryID AS category_id, COALESCE(c.Name, 'Uncategorized') AS category,
       SUM(d.LineTotal) AS revenue, SUM(d.OrderQty) AS units
"""
    + _FROM
    + _CURRENT_PERIOD
    + """
GROUP BY c.ProductCategoryID, c.Name
ORDER BY revenue DESC
"""
    + RECOMPILE
)

_CHANNEL_SQL = text(
    """
SELECT h.OnlineOrderFlag AS online,
       SUM(d.LineTotal) AS revenue, COUNT(DISTINCT h.SalesOrderID) AS orders
"""
    + _FROM
    + _CURRENT_PERIOD
    + """
GROUP BY h.OnlineOrderFlag
"""
    + RECOMPILE
)

_TOP_PRODUCTS_SQL = text(
    f"""
SELECT TOP ({TOP_PRODUCTS}) p.ProductID AS product_id, p.Name AS product,
       COALESCE(c.Name, 'Uncategorized') AS category,
       SUM(d.LineTotal) AS revenue, SUM(d.OrderQty) AS units
"""
    + _FROM
    + _CURRENT_PERIOD
    + """
GROUP BY p.ProductID, p.Name, c.Name
ORDER BY revenue DESC
"""
    + RECOMPILE
)

_TERRITORY_OPTIONS_SQL = text(
    "SELECT TerritoryID AS id, Name AS name, [Group] AS territory_group "
    "FROM Sales.SalesTerritory ORDER BY [Group], Name"
)
_CATEGORY_OPTIONS_SQL = text(
    "SELECT ProductCategoryID AS id, Name AS name FROM Production.ProductCategory ORDER BY Name"
)
_DATA_BOUNDS_SQL = text(
    "SELECT MIN(OrderDate) AS data_start, MAX(OrderDate) AS data_end FROM Sales.SalesOrderHeader"
)


class SalesDashboardService:
    def __init__(self, executor: SqlExecutor) -> None:
        self._executor = executor

    async def filter_options(self, principal: Principal) -> SalesFilterOptions:
        authorize(principal, Permission.SALES_READ)
        territories, categories, (data_start, data_end) = await asyncio.gather(
            self._executor.fetch_all(_TERRITORY_OPTIONS_SQL),
            self._executor.fetch_all(_CATEGORY_OPTIONS_SQL),
            self.data_bounds(),
        )
        return SalesFilterOptions(
            territories=[TerritoryOption(**row) for row in territories.rows],
            categories=[CategoryOption(**row) for row in categories.rows],
            data_start=data_start,
            data_end=data_end,
            data_source=DATA_SOURCE,
        )

    async def summary(
        self,
        principal: Principal,
        *,
        start: date | None = None,
        end: date | None = None,
        territory_id: int | None = None,
        category_id: int | None = None,
    ) -> SalesDashboard:
        authorize(principal, Permission.SALES_READ)
        if start is None or end is None:
            _, data_end = await self.data_bounds()
            start, end = default_period(data_end)
        previous = previous_period(start, end)
        params: dict[str, Any] = {
            "start": start,
            "end_exclusive": end + timedelta(days=1),
            "previous_start": previous.start,
            "territory_id": territory_id,
            "category_id": category_id,
        }
        kpis, monthly, territories, categories, channels, products = await asyncio.gather(
            self._executor.fetch_all(_KPI_SQL, params),
            self._executor.fetch_all(_MONTHLY_SQL, params),
            self._executor.fetch_all(_TERRITORY_SQL, params),
            self._executor.fetch_all(_CATEGORY_SQL, params),
            self._executor.fetch_all(_CHANNEL_SQL, params),
            self._executor.fetch_all(_TOP_PRODUCTS_SQL, params),
        )
        return SalesDashboard(
            period=DateRange(start=start, end=end),
            previous_period=previous,
            filters=AppliedFilters(territory_id=territory_id, category_id=category_id),
            currency=CURRENCY,
            kpis=build_kpis(kpis.rows),
            monthly=build_monthly(monthly.rows, start, end),
            by_territory=[
                TerritorySales(
                    territory_id=row["territory_id"],
                    territory=row["territory"],
                    territory_group=row["territory_group"],
                    revenue=money(row["revenue"]),
                    orders=int(row["orders"]),
                )
                for row in territories.rows
            ],
            by_category=[
                CategorySales(
                    category_id=row["category_id"],
                    category=row["category"],
                    revenue=money(row["revenue"]),
                    units=int(row["units"]),
                )
                for row in categories.rows
            ],
            by_channel=[
                ChannelSales(
                    channel="Online" if row["online"] else "Reseller",
                    revenue=money(row["revenue"]),
                    orders=int(row["orders"]),
                )
                for row in channels.rows
            ],
            top_products=[
                ProductSales(
                    product_id=row["product_id"],
                    product=row["product"],
                    category=row["category"],
                    revenue=money(row["revenue"]),
                    units=int(row["units"]),
                )
                for row in products.rows
            ],
            data_source=DATA_SOURCE,
            generated_at=datetime.now(UTC),
        )

    async def overview(self, principal: Principal) -> DepartmentOverview:
        """Headline KPIs and the monthly revenue trend for the latest 12 months."""
        authorize(principal, Permission.SALES_READ)
        _, data_end = await self.data_bounds()
        start, end = default_period(data_end)
        return await self.overview_for_period(principal, start, end)

    async def overview_for_period(
        self, principal: Principal, start: date, end: date
    ) -> DepartmentOverview:
        authorize(principal, Permission.SALES_READ)
        previous = previous_period(start, end)
        params: dict[str, Any] = {
            "start": start,
            "end_exclusive": end + timedelta(days=1),
            "previous_start": previous.start,
            "territory_id": None,
            "category_id": None,
        }
        kpis, monthly = await asyncio.gather(
            self._executor.fetch_all(_KPI_SQL, params),
            self._executor.fetch_all(_MONTHLY_SQL, params),
        )
        return DepartmentOverview(
            department=Department.SALES,
            title="Sales",
            period=DateRange(start=start, end=end),
            kpis=[k for k in build_kpis(kpis.rows) if k.id in _OVERVIEW_KPIS],
            trend=[
                TrendPoint(period=m.month, value=m.revenue)
                for m in build_monthly(monthly.rows, start, end)
            ],
            trend_label="Revenue",
            trend_unit="USD",
        )

    async def monthly_trend(self, principal: Principal, start: date, end: date) -> list[TrendPoint]:
        """Monthly revenue only (one query), e.g. for cross-department comparisons."""
        authorize(principal, Permission.SALES_READ)
        params: dict[str, Any] = {
            "start": start,
            "end_exclusive": end + timedelta(days=1),
            "territory_id": None,
            "category_id": None,
        }
        monthly = await self._executor.fetch_all(_MONTHLY_SQL, params)
        return [
            TrendPoint(period=m.month, value=m.revenue)
            for m in build_monthly(monthly.rows, start, end)
        ]

    async def data_bounds(self) -> tuple[date, date]:
        result = await self._executor.fetch_all(_DATA_BOUNDS_SQL)
        row = result.rows[0] if result.rows else {}
        data_start, data_end = row.get("data_start"), row.get("data_end")
        if data_start is None or data_end is None:
            raise NoSalesDataError("No sales orders found")
        return as_date(data_start), as_date(data_end)


def build_kpis(rows: Sequence[Mapping[str, Any]]) -> list[Kpi]:
    by_period = {row["period"]: row for row in rows}
    current = _period_values(by_period.get("current"))
    previous = _period_values(by_period.get("previous")) if "previous" in by_period else None
    return common.build_kpis(_KPI_DEFINITIONS, current, previous)


def _period_values(row: Mapping[str, Any] | None) -> dict[str, float]:
    revenue = money(row["revenue"]) if row else 0.0
    orders = int(row["orders"]) if row else 0
    return {
        "revenue": revenue,
        "orders": float(orders),
        "average_order_value": money(Decimal(str(revenue)) / orders) if orders else 0.0,
        "units": float(int(row["units"])) if row else 0.0,
        "customers": float(int(row["customers"])) if row else 0.0,
    }


def build_monthly(rows: Sequence[Mapping[str, Any]], start: date, end: date) -> list[MonthlySales]:
    """One point per calendar month in the period; months without orders are real zeros."""
    found = rows_by_month(rows)
    points: list[MonthlySales] = []
    for year, month in iter_months(start, end):
        row = found.get((year, month))
        points.append(
            MonthlySales(
                month=month_key(year, month),
                revenue=money(row["revenue"]) if row else 0.0,
                orders=int(row["orders"]) if row else 0,
            )
        )
    return points
