"""Sales dashboard: KPI definitions and parameterized queries over AdventureWorks.

Revenue is defined from order lines (``Sales.SalesOrderDetail.LineTotal``) so that the product
category filter and every breakdown add up to the same total. Only objects allowed for the Sales
department in ``docs/architecture/security.md`` are queried; no customer PII is read.
"""

import asyncio
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import text

from app.database.executor import SqlExecutor
from app.security.permissions import Permission, Principal

DATA_SOURCE = "AdventureWorks2022 (Microsoft sample database, fictional data)"
CURRENCY = "USD"
DEFAULT_PERIOD_MONTHS = 12
TOP_PRODUCTS = 10


class DashboardAccessDeniedError(Exception):
    """Raised when a principal reaches the service without the required permission."""


class NoSalesDataError(Exception):
    """The database contains no sales orders, so no default period can be derived."""


class DateRange(BaseModel):
    start: date
    end: date


class Kpi(BaseModel):
    id: Literal["revenue", "orders", "average_order_value", "units", "customers"]
    label: str
    value: float
    previous_value: float | None
    unit: Literal["USD", "count"]
    definition: str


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


_KPI_DEFINITIONS: Mapping[str, tuple[str, Literal["USD", "count"], str]] = {
    "revenue": (
        "Revenue",
        "USD",
        "Sum of order line totals (unit price x quantity, less discounts), excluding tax and "
        "freight, for orders dated in the selected period.",
    ),
    "orders": (
        "Orders",
        "count",
        "Number of distinct sales orders with at least one line matching the filters.",
    ),
    "average_order_value": ("Average order value", "USD", "Revenue divided by orders."),
    "units": ("Units sold", "count", "Sum of ordered quantities on matching order lines."),
    "customers": (
        "Active customers",
        "count",
        "Distinct customers who placed at least one matching order.",
    ),
}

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
    """
SELECT x.period,
       SUM(x.LineTotal) AS revenue,
       COUNT(DISTINCT x.SalesOrderID) AS orders,
       SUM(x.OrderQty) AS units,
       COUNT(DISTINCT x.CustomerID) AS customers
FROM (
  SELECT CASE WHEN h.OrderDate >= :start THEN 'current' ELSE 'previous' END AS period,
         h.SalesOrderID, h.CustomerID, d.LineTotal, d.OrderQty
"""
    + _FROM
    + "WHERE h.OrderDate >= :previous_start AND h.OrderDate < :end_exclusive"
    + _OPTIONAL_FILTERS
    + """
) AS x
GROUP BY x.period
"""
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
        _authorize(principal)
        territories, categories, (data_start, data_end) = await asyncio.gather(
            self._executor.fetch_all(_TERRITORY_OPTIONS_SQL),
            self._executor.fetch_all(_CATEGORY_OPTIONS_SQL),
            self._data_bounds(),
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
        _authorize(principal)
        if start is None or end is None:
            _, data_end = await self._data_bounds()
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
                    revenue=_money(row["revenue"]),
                    orders=int(row["orders"]),
                )
                for row in territories.rows
            ],
            by_category=[
                CategorySales(
                    category_id=row["category_id"],
                    category=row["category"],
                    revenue=_money(row["revenue"]),
                    units=int(row["units"]),
                )
                for row in categories.rows
            ],
            by_channel=[
                ChannelSales(
                    channel="Online" if row["online"] else "Reseller",
                    revenue=_money(row["revenue"]),
                    orders=int(row["orders"]),
                )
                for row in channels.rows
            ],
            top_products=[
                ProductSales(
                    product_id=row["product_id"],
                    product=row["product"],
                    category=row["category"],
                    revenue=_money(row["revenue"]),
                    units=int(row["units"]),
                )
                for row in products.rows
            ],
            data_source=DATA_SOURCE,
            generated_at=datetime.now(UTC),
        )

    async def _data_bounds(self) -> tuple[date, date]:
        result = await self._executor.fetch_all(_DATA_BOUNDS_SQL)
        row = result.rows[0] if result.rows else {}
        data_start, data_end = row.get("data_start"), row.get("data_end")
        if data_start is None or data_end is None:
            raise NoSalesDataError("No sales orders found")
        return _as_date(data_start), _as_date(data_end)


def _authorize(principal: Principal) -> None:
    # Defence in depth: the API dependency already checked this permission.
    if not principal.has(Permission.SALES_READ):
        raise DashboardAccessDeniedError


def default_period(data_end: date) -> tuple[date, date]:
    """The last ``DEFAULT_PERIOD_MONTHS`` full calendar months up to the latest order date."""
    month_index = data_end.year * 12 + data_end.month - 1 - (DEFAULT_PERIOD_MONTHS - 1)
    return date(month_index // 12, month_index % 12 + 1, 1), data_end


def previous_period(start: date, end: date) -> DateRange:
    """The period of equal length immediately before ``start``."""
    length = end - start
    previous_end = start - timedelta(days=1)
    return DateRange(start=previous_end - length, end=previous_end)


def build_kpis(rows: Sequence[Mapping[str, Any]]) -> list[Kpi]:
    by_period = {row["period"]: row for row in rows}
    current = _period_values(by_period.get("current"))
    previous = _period_values(by_period.get("previous")) if "previous" in by_period else None
    kpis: list[Kpi] = []
    for kpi_id, (label, unit, definition) in _KPI_DEFINITIONS.items():
        kpis.append(
            Kpi(
                id=kpi_id,
                label=label,
                value=current[kpi_id],
                previous_value=previous[kpi_id] if previous else None,
                unit=unit,
                definition=definition,
            )
        )
    return kpis


def _period_values(row: Mapping[str, Any] | None) -> dict[str, float]:
    revenue = _money(row["revenue"]) if row else 0.0
    orders = int(row["orders"]) if row else 0
    return {
        "revenue": revenue,
        "orders": float(orders),
        "average_order_value": _money(Decimal(str(revenue)) / orders) if orders else 0.0,
        "units": float(int(row["units"])) if row else 0.0,
        "customers": float(int(row["customers"])) if row else 0.0,
    }


def build_monthly(rows: Sequence[Mapping[str, Any]], start: date, end: date) -> list[MonthlySales]:
    """One point per calendar month in the period; months without orders are real zeros."""
    found = {(int(r["order_year"]), int(r["order_month"])): r for r in rows}
    points: list[MonthlySales] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        row = found.get((year, month))
        points.append(
            MonthlySales(
                month=f"{year:04d}-{month:02d}",
                revenue=_money(row["revenue"]) if row else 0.0,
                orders=int(row["orders"]) if row else 0,
            )
        )
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return points


def _money(value: Decimal | float | int | None) -> float:
    amount = value if isinstance(value, Decimal) else Decimal(str(value or 0))
    return float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _as_date(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value
