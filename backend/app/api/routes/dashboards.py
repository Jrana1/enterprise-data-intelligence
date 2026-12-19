"""Department dashboard endpoints. Filtering and KPI calculation happen server-side."""

import logging
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.dashboards.sales import (
    DashboardAccessDeniedError,
    NoSalesDataError,
    SalesDashboard,
    SalesDashboardService,
    SalesFilterOptions,
)
from app.database.executor import DataSourceUnavailableError, QueryExecutionError, SqlExecutor
from app.security.dependencies import require_permissions
from app.security.permissions import Permission, Principal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/dashboards", tags=["dashboards"])

MAX_PERIOD_DAYS = 3660
# Far outside the sample data, but inside what Python date arithmetic and SQL Server datetime
# support, so extreme input is a 422 instead of an overflow.
MIN_DATE = date(1900, 1, 1)
MAX_DATE = date(2100, 12, 31)

SalesReader = Annotated[Principal, Depends(require_permissions(Permission.SALES_READ))]


def get_sales_dashboard_service(request: Request) -> SalesDashboardService:
    executor: SqlExecutor = request.app.state.sql_executor
    return SalesDashboardService(executor)


SalesService = Annotated[SalesDashboardService, Depends(get_sales_dashboard_service)]


@router.get("/sales/filters", response_model=SalesFilterOptions)
async def sales_filter_options(principal: SalesReader, service: SalesService) -> SalesFilterOptions:
    try:
        return await service.filter_options(principal)
    except _SERVICE_ERRORS as exc:
        raise _to_http_error(exc) from exc


@router.get("/sales/summary", response_model=SalesDashboard)
async def sales_summary(
    principal: SalesReader,
    service: SalesService,
    start_date: Annotated[date | None, Query(ge=MIN_DATE, le=MAX_DATE)] = None,
    end_date: Annotated[date | None, Query(ge=MIN_DATE, le=MAX_DATE)] = None,
    territory_id: Annotated[int | None, Query(gt=0, le=1_000_000)] = None,
    category_id: Annotated[int | None, Query(gt=0, le=1_000_000)] = None,
) -> SalesDashboard:
    if (start_date is None) != (end_date is None):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Provide both start_date and end_date"
        )
    if start_date is not None and end_date is not None:
        if start_date > end_date:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "start_date must not be after end_date"
            )
        if (end_date - start_date).days > MAX_PERIOD_DAYS:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Date range is too long")
    try:
        return await service.summary(
            principal,
            start=start_date,
            end=end_date,
            territory_id=territory_id,
            category_id=category_id,
        )
    except _SERVICE_ERRORS as exc:
        raise _to_http_error(exc) from exc


_SERVICE_ERRORS = (
    DashboardAccessDeniedError,
    DataSourceUnavailableError,
    QueryExecutionError,
    NoSalesDataError,
)


def _to_http_error(exc: Exception) -> HTTPException:
    """Map known service errors to generic HTTP errors. Anything else reaches the 500 handler."""
    if isinstance(exc, DashboardAccessDeniedError):
        return HTTPException(status.HTTP_403_FORBIDDEN, "Forbidden")
    if isinstance(exc, DataSourceUnavailableError):
        logger.warning("Sales dashboard requested but no usable SQL Server is configured")
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Data source is unavailable")
    if isinstance(exc, QueryExecutionError):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Data source error")
    return HTTPException(status.HTTP_404_NOT_FOUND, "No sales data available")
