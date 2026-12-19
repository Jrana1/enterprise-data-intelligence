"""Enterprise overview: department summaries limited to what the principal may read.

Each department section is produced by that department's dashboard service, which re-checks its
own permission. Combining departments (sales revenue next to purchasing spend) is a
cross-department aggregation and is only built when ``Principal.can_access_departments`` allows
it, i.e. both department permissions plus ``analytics:cross_department``.

Sections are independent: if one department's data cannot be loaded, the others are still
returned and the failed department is listed in ``unavailable_departments``.
"""

import asyncio
import logging
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

from app.dashboards.common import (
    DATA_SOURCE,
    DateRange,
    DepartmentOverview,
    NoDataError,
    default_period,
)
from app.dashboards.hr import HrDashboardService
from app.dashboards.purchasing import PurchasingDashboardService
from app.dashboards.sales import SalesDashboardService
from app.database.executor import DataSourceUnavailableError, QueryExecutionError, SqlExecutor
from app.security.permissions import Department, Principal

logger = logging.getLogger(__name__)

COMPARISON_DEPARTMENTS = frozenset({Department.SALES, Department.PURCHASING})
# Data problems that affect one section only; anything else is a real error and propagates.
_SECTION_ERRORS = (NoDataError, QueryExecutionError, DataSourceUnavailableError)


class ComparisonPoint(BaseModel):
    month: str
    sales_revenue: float
    purchasing_spend: float


class CrossDepartmentComparison(BaseModel):
    period: DateRange
    points: list[ComparisonPoint]
    note: str


class OverviewDashboard(BaseModel):
    departments: list[DepartmentOverview]
    # Readable departments whose data could not be loaded right now.
    unavailable_departments: list[Department]
    comparison: CrossDepartmentComparison | None
    # Why the comparison is missing: the principal lacks analytics:cross_department
    # ("not_permitted"), cannot read both departments ("not_applicable"), or loading failed.
    comparison_unavailable_reason: Literal["not_permitted", "not_applicable", "unavailable"] | None
    data_source: str
    generated_at: datetime


class OverviewService:
    def __init__(self, executor: SqlExecutor) -> None:
        self._sales = SalesDashboardService(executor)
        self._purchasing = PurchasingDashboardService(executor)
        self._hr = HrDashboardService(executor)

    async def overview(self, principal: Principal) -> OverviewDashboard:
        readable = principal.departments
        builders = {
            Department.SALES: self._sales.overview,
            Department.PURCHASING: self._purchasing.overview,
            Department.HR: self._hr.overview,
        }
        requested = [department for department in builders if department in readable]

        if not readable >= COMPARISON_DEPARTMENTS:
            reason: Literal["not_permitted", "not_applicable", "unavailable"] | None = (
                "not_applicable"
            )
        elif principal.can_access_departments(COMPARISON_DEPARTMENTS):
            reason = None
        else:
            reason = "not_permitted"

        results = await asyncio.gather(
            *(_section(builders[d](principal), d) for d in requested),
            _section(self._comparison(principal), None) if reason is None else _nothing(),
        )
        sections = results[:-1]
        comparison_result = results[-1]

        failed = [d for d, (_, error) in zip(requested, sections, strict=True) if error]
        if requested and len(failed) == len(requested):
            # Nothing could be loaded: surface the error instead of an empty page.
            first_error = next(error for _, error in sections if error is not None)
            raise first_error

        comparison, comparison_error = comparison_result
        if comparison_error is not None:
            reason = "unavailable"
        return OverviewDashboard(
            departments=[section for section, error in sections if section and not error],
            unavailable_departments=failed,
            comparison=comparison,
            comparison_unavailable_reason=reason,
            data_source=DATA_SOURCE,
            generated_at=datetime.now(UTC),
        )

    async def _comparison(self, principal: Principal) -> CrossDepartmentComparison:
        (sales_start, sales_end), (purchasing_start, purchasing_end) = await asyncio.gather(
            self._sales.data_bounds(), self._purchasing.data_bounds()
        )
        # Only months covered by both data sets, so a missing series is never shown as zero.
        start, end = default_period(min(sales_end, purchasing_end))
        start = max(start, sales_start, purchasing_start)
        revenue, spend = await asyncio.gather(
            self._sales.monthly_trend(principal, start, end),
            self._purchasing.monthly_trend(principal, start, end),
        )
        spend_by_month = {point.period: point.value for point in spend}
        return CrossDepartmentComparison(
            period=DateRange(start=start, end=end),
            points=[
                ComparisonPoint(
                    month=point.period,
                    sales_revenue=point.value,
                    purchasing_spend=spend_by_month.get(point.period, 0.0),
                )
                for point in revenue
            ],
            note="Revenue and purchasing spend side by side for months covered by both data "
            "sets. Timing differences between buying and selling mean this is not a margin.",
        )


async def _section[T](
    work: Awaitable[T], department: Department | None
) -> tuple[T | None, Exception | None]:
    try:
        return await work, None
    except _SECTION_ERRORS as exc:
        logger.warning(
            "Overview section unavailable",
            extra={
                "department": str(department) if department else "comparison",
                "error_type": type(exc).__name__,
            },
        )
        return None, exc


async def _nothing() -> tuple[None, None]:
    return None, None
