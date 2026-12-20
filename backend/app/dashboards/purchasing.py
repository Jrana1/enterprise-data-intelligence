"""Purchasing dashboard over AdventureWorks ``Purchasing`` and ``Production`` product tables.

Spend is defined from purchase order lines (``PurchaseOrderDetail.LineTotal``) of orders that were
not rejected, so category/vendor filters and breakdowns add up to the same total. Vendor contact
PII (``Person.*``) is never read; vendors are businesses and appear by company name only.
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
    ratio,
    rows_by_month,
)
from app.database.executor import SqlExecutor
from app.security.permissions import Department, Permission, Principal

TOP_VENDORS = 10
REJECTED_STATUS = 3
STATUS_NAMES: Mapping[int, str] = {1: "Pending", 2: "Approved", 3: "Rejected", 4: "Complete"}


class MonthlySpend(BaseModel):
    month: str
    spend: float
    orders: int


class VendorSpend(BaseModel):
    vendor_id: int
    vendor: str
    spend: float
    orders: int


class CategorySpend(BaseModel):
    category_id: int | None
    category: str
    spend: float
    units: int


class ShipMethodSpend(BaseModel):
    ship_method: str
    spend: float
    orders: int


class StatusCount(BaseModel):
    status: Literal["Pending", "Approved", "Rejected", "Complete", "Unknown"]
    orders: int
    value: float


class PurchasingFilters(BaseModel):
    vendor_id: int | None
    category_id: int | None


class PurchasingDashboard(BaseModel):
    period: DateRange
    previous_period: DateRange
    filters: PurchasingFilters
    currency: str
    kpis: list[Kpi]
    monthly: list[MonthlySpend]
    top_vendors: list[VendorSpend]
    by_category: list[CategorySpend]
    by_ship_method: list[ShipMethodSpend]
    by_status: list[StatusCount]
    data_source: str
    generated_at: datetime


class VendorOption(BaseModel):
    id: int
    name: str


class CategoryOption(BaseModel):
    id: int
    name: str


class PurchasingFilterOptions(BaseModel):
    vendors: list[VendorOption]
    categories: list[CategoryOption]
    data_start: date
    data_end: date
    data_source: str


_KPI_DEFINITIONS: Mapping[str, KpiDefinition] = {
    "spend": KpiDefinition(
        label="Purchasing spend",
        unit="USD",
        higher_is_better=None,
        definition="Sum of purchase order line totals (unit price x quantity) for orders dated in "
        "the selected period, excluding rejected orders, tax and freight.",
    ),
    "purchase_orders": KpiDefinition(
        label="Purchase orders",
        higher_is_better=None,
        unit="count",
        definition="Distinct purchase orders (excluding rejected) with at least one matching line.",
    ),
    "average_order_value": KpiDefinition(
        label="Average PO value",
        unit="USD",
        higher_is_better=None,
        definition="Purchasing spend divided by orders.",
    ),
    "active_vendors": KpiDefinition(
        label="Active vendors",
        higher_is_better=None,
        unit="count",
        definition="Distinct vendors with at least one matching purchase order.",
    ),
    "rejection_rate": KpiDefinition(
        label="Rejection rate",
        unit="percent",
        definition="Rejected quantity divided by received quantity on matching order lines "
        "(goods failing inspection). Lower is better.",
        higher_is_better=False,
    ),
}
_OVERVIEW_KPIS = ("spend", "purchase_orders", "rejection_rate")

# Static SQL only; filters are bound parameters (CAST gives NULL parameters a type).
_FROM = """
FROM Purchasing.PurchaseOrderHeader AS h
JOIN Purchasing.PurchaseOrderDetail AS d ON d.PurchaseOrderID = h.PurchaseOrderID
JOIN Production.Product AS p ON p.ProductID = d.ProductID
LEFT JOIN Production.ProductSubcategory AS sc ON sc.ProductSubcategoryID = p.ProductSubcategoryID
LEFT JOIN Production.ProductCategory AS c ON c.ProductCategoryID = sc.ProductCategoryID
"""
_OPTIONAL_FILTERS = """
  AND (CAST(:vendor_id AS int) IS NULL OR h.VendorID = :vendor_id)
  AND (CAST(:category_id AS int) IS NULL OR c.ProductCategoryID = :category_id)
"""
_PERIOD = "WHERE h.OrderDate >= :start AND h.OrderDate < :end_exclusive" + _OPTIONAL_FILTERS
_NOT_REJECTED = f"  AND h.Status <> {REJECTED_STATUS}\n"

_KPI_SQL = text(
    # Order lines are aggregated per purchase order first (cheaper than DISTINCT over all lines).
    """
SELECT o.period,
       SUM(o.spend) AS spend,
       COUNT(*) AS orders,
       COUNT(DISTINCT o.VendorID) AS vendors,
       SUM(o.received) AS received,
       SUM(o.rejected) AS rejected
FROM (
  SELECT CASE WHEN h.OrderDate >= :start THEN 'current' ELSE 'previous' END AS period,
         h.PurchaseOrderID, h.VendorID, SUM(d.LineTotal) AS spend,
         SUM(d.ReceivedQty) AS received, SUM(d.RejectedQty) AS rejected
"""
    + _FROM
    + "WHERE h.OrderDate >= :previous_start AND h.OrderDate < :end_exclusive"
    + _OPTIONAL_FILTERS
    + _NOT_REJECTED
    + """
  GROUP BY h.PurchaseOrderID, h.VendorID, h.OrderDate
) AS o
GROUP BY o.period
"""
    + RECOMPILE
)

_MONTHLY_SQL = text(
    """
SELECT YEAR(h.OrderDate) AS order_year, MONTH(h.OrderDate) AS order_month,
       SUM(d.LineTotal) AS spend, COUNT(DISTINCT h.PurchaseOrderID) AS orders
"""
    + _FROM
    + _PERIOD
    + _NOT_REJECTED
    + """
GROUP BY YEAR(h.OrderDate), MONTH(h.OrderDate)
ORDER BY order_year, order_month
"""
    + RECOMPILE
)

_VENDOR_SQL = text(
    f"""
SELECT TOP ({TOP_VENDORS}) v.BusinessEntityID AS vendor_id, v.Name AS vendor,
       SUM(d.LineTotal) AS spend, COUNT(DISTINCT h.PurchaseOrderID) AS orders
"""
    + _FROM
    + "JOIN Purchasing.Vendor AS v ON v.BusinessEntityID = h.VendorID\n"
    + _PERIOD
    + _NOT_REJECTED
    + """
GROUP BY v.BusinessEntityID, v.Name
ORDER BY spend DESC
"""
    + RECOMPILE
)

_CATEGORY_SQL = text(
    """
SELECT c.ProductCategoryID AS category_id, COALESCE(c.Name, 'Uncategorized') AS category,
       SUM(d.LineTotal) AS spend, SUM(d.OrderQty) AS units
"""
    + _FROM
    + _PERIOD
    + _NOT_REJECTED
    + """
GROUP BY c.ProductCategoryID, c.Name
ORDER BY spend DESC
"""
    + RECOMPILE
)

_SHIP_METHOD_SQL = text(
    """
SELECT sm.Name AS ship_method, SUM(d.LineTotal) AS spend,
       COUNT(DISTINCT h.PurchaseOrderID) AS orders
"""
    + _FROM
    + "JOIN Purchasing.ShipMethod AS sm ON sm.ShipMethodID = h.ShipMethodID\n"
    + _PERIOD
    + _NOT_REJECTED
    + """
GROUP BY sm.Name
ORDER BY spend DESC
"""
    + RECOMPILE
)

# All statuses, including rejected orders, to show the approval pipeline.
_STATUS_SQL = text(
    """
SELECT h.Status AS status, COUNT(DISTINCT h.PurchaseOrderID) AS orders, SUM(d.LineTotal) AS value
"""
    + _FROM
    + _PERIOD
    + """
GROUP BY h.Status
ORDER BY h.Status
"""
    + RECOMPILE
)

_VENDOR_OPTIONS_SQL = text(
    "SELECT v.BusinessEntityID AS id, v.Name AS name FROM Purchasing.Vendor AS v "
    "WHERE EXISTS (SELECT 1 FROM Purchasing.PurchaseOrderHeader AS h "
    "WHERE h.VendorID = v.BusinessEntityID) ORDER BY v.Name"
)
_CATEGORY_OPTIONS_SQL = text(
    "SELECT ProductCategoryID AS id, Name AS name FROM Production.ProductCategory ORDER BY Name"
)
_DATA_BOUNDS_SQL = text(
    "SELECT MIN(OrderDate) AS data_start, MAX(OrderDate) AS data_end "
    "FROM Purchasing.PurchaseOrderHeader"
)


class PurchasingDashboardService:
    def __init__(self, executor: SqlExecutor) -> None:
        self._executor = executor

    async def filter_options(self, principal: Principal) -> PurchasingFilterOptions:
        authorize(principal, Permission.PURCHASING_READ)
        vendors, categories, (data_start, data_end) = await asyncio.gather(
            self._executor.fetch_all(_VENDOR_OPTIONS_SQL),
            self._executor.fetch_all(_CATEGORY_OPTIONS_SQL),
            self.data_bounds(),
        )
        return PurchasingFilterOptions(
            vendors=[VendorOption(**row) for row in vendors.rows],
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
        vendor_id: int | None = None,
        category_id: int | None = None,
    ) -> PurchasingDashboard:
        authorize(principal, Permission.PURCHASING_READ)
        if start is None or end is None:
            _, data_end = await self.data_bounds()
            start, end = default_period(data_end)
        previous = previous_period(start, end)
        params = _params(start, end, previous, vendor_id, category_id)
        kpis, monthly, vendors, categories, ship_methods, statuses = await asyncio.gather(
            self._executor.fetch_all(_KPI_SQL, params),
            self._executor.fetch_all(_MONTHLY_SQL, params),
            self._executor.fetch_all(_VENDOR_SQL, params),
            self._executor.fetch_all(_CATEGORY_SQL, params),
            self._executor.fetch_all(_SHIP_METHOD_SQL, params),
            self._executor.fetch_all(_STATUS_SQL, params),
        )
        return PurchasingDashboard(
            period=DateRange(start=start, end=end),
            previous_period=previous,
            filters=PurchasingFilters(vendor_id=vendor_id, category_id=category_id),
            currency=CURRENCY,
            kpis=build_kpis(kpis.rows),
            monthly=build_monthly(monthly.rows, start, end),
            top_vendors=[
                VendorSpend(
                    vendor_id=row["vendor_id"],
                    vendor=row["vendor"],
                    spend=money(row["spend"]),
                    orders=int(row["orders"]),
                )
                for row in vendors.rows
            ],
            by_category=[
                CategorySpend(
                    category_id=row["category_id"],
                    category=row["category"],
                    spend=money(row["spend"]),
                    units=int(row["units"]),
                )
                for row in categories.rows
            ],
            by_ship_method=[
                ShipMethodSpend(
                    ship_method=row["ship_method"],
                    spend=money(row["spend"]),
                    orders=int(row["orders"]),
                )
                for row in ship_methods.rows
            ],
            by_status=[
                StatusCount(
                    status=STATUS_NAMES.get(int(row["status"]), "Unknown"),
                    orders=int(row["orders"]),
                    value=money(row["value"]),
                )
                for row in statuses.rows
            ],
            data_source=DATA_SOURCE,
            generated_at=datetime.now(UTC),
        )

    async def overview(self, principal: Principal) -> DepartmentOverview:
        authorize(principal, Permission.PURCHASING_READ)
        _, data_end = await self.data_bounds()
        start, end = default_period(data_end)
        return await self.overview_for_period(principal, start, end)

    async def overview_for_period(
        self, principal: Principal, start: date, end: date
    ) -> DepartmentOverview:
        authorize(principal, Permission.PURCHASING_READ)
        params = _params(start, end, previous_period(start, end), None, None)
        kpis, monthly = await asyncio.gather(
            self._executor.fetch_all(_KPI_SQL, params),
            self._executor.fetch_all(_MONTHLY_SQL, params),
        )
        return DepartmentOverview(
            department=Department.PURCHASING,
            title="Purchasing",
            period=DateRange(start=start, end=end),
            kpis=[k for k in build_kpis(kpis.rows) if k.id in _OVERVIEW_KPIS],
            trend=[
                TrendPoint(period=m.month, value=m.spend)
                for m in build_monthly(monthly.rows, start, end)
            ],
            trend_label="Purchasing spend",
            trend_unit="USD",
        )

    async def monthly_trend(self, principal: Principal, start: date, end: date) -> list[TrendPoint]:
        """Monthly spend only (one query), e.g. for cross-department comparisons."""
        authorize(principal, Permission.PURCHASING_READ)
        params = _params(start, end, previous_period(start, end), None, None)
        monthly = await self._executor.fetch_all(_MONTHLY_SQL, params)
        return [
            TrendPoint(period=m.month, value=m.spend)
            for m in build_monthly(monthly.rows, start, end)
        ]

    async def data_bounds(self) -> tuple[date, date]:
        result = await self._executor.fetch_all(_DATA_BOUNDS_SQL)
        row = result.rows[0] if result.rows else {}
        data_start, data_end = row.get("data_start"), row.get("data_end")
        if data_start is None or data_end is None:
            raise NoDataError("No purchase orders found")
        return as_date(data_start), as_date(data_end)


def _params(
    start: date,
    end: date,
    previous: DateRange,
    vendor_id: int | None,
    category_id: int | None,
) -> dict[str, Any]:
    return {
        "start": start,
        "end_exclusive": end + timedelta(days=1),
        "previous_start": previous.start,
        "vendor_id": vendor_id,
        "category_id": category_id,
    }


def build_kpis(rows: Sequence[Mapping[str, Any]]) -> list[Kpi]:
    by_period = {row["period"]: row for row in rows}
    current = _period_values(by_period.get("current"))
    previous = _period_values(by_period.get("previous")) if "previous" in by_period else None
    return common.build_kpis(_KPI_DEFINITIONS, current, previous)


def _period_values(row: Mapping[str, Any] | None) -> dict[str, float]:
    spend = money(row["spend"]) if row else 0.0
    orders = int(row["orders"]) if row else 0
    return {
        "spend": spend,
        "purchase_orders": float(orders),
        "average_order_value": money(Decimal(str(spend)) / orders) if orders else 0.0,
        "active_vendors": float(int(row["vendors"])) if row else 0.0,
        "rejection_rate": ratio(row["rejected"], row["received"]) if row else 0.0,
    }


def build_monthly(rows: Sequence[Mapping[str, Any]], start: date, end: date) -> list[MonthlySpend]:
    found = rows_by_month(rows)
    points: list[MonthlySpend] = []
    for year, month in iter_months(start, end):
        row = found.get((year, month))
        points.append(
            MonthlySpend(
                month=month_key(year, month),
                spend=money(row["spend"]) if row else 0.0,
                orders=int(row["orders"]) if row else 0,
            )
        )
    return points
