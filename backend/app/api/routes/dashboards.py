"""Department dashboard endpoints. Filtering and KPI calculation happen server-side."""

import logging
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.analytics.overview import OverviewDashboard, OverviewService
from app.dashboards.common import DashboardAccessDeniedError, NoDataError
from app.dashboards.hr import HrDashboard, HrDashboardService, HrFilterOptions
from app.dashboards.purchasing import (
    PurchasingDashboard,
    PurchasingDashboardService,
    PurchasingFilterOptions,
)
from app.dashboards.sales import SalesDashboard, SalesDashboardService, SalesFilterOptions
from app.database.executor import DataSourceUnavailableError, QueryExecutionError, SqlExecutor
from app.security.dependencies import require_any_permission, require_permissions
from app.security.permissions import Permission, Principal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/dashboards", tags=["dashboards"])

MAX_PERIOD_DAYS = 3660
# Far outside the sample data, but inside what Python date arithmetic and SQL Server datetime
# support, so extreme input is a 422 instead of an overflow.
MIN_DATE = date(1900, 1, 1)
MAX_DATE = date(2100, 12, 31)

SalesReader = Annotated[Principal, Depends(require_permissions(Permission.SALES_READ))]
HrReader = Annotated[Principal, Depends(require_permissions(Permission.HR_READ))]
PurchasingReader = Annotated[Principal, Depends(require_permissions(Permission.PURCHASING_READ))]
DepartmentReader = Annotated[
    Principal,
    Depends(
        require_any_permission(
            Permission.SALES_READ, Permission.HR_READ, Permission.PURCHASING_READ
        )
    ),
]

StartDate = Annotated[date | None, Query(ge=MIN_DATE, le=MAX_DATE)]
EndDate = Annotated[date | None, Query(ge=MIN_DATE, le=MAX_DATE)]
OptionalId = Annotated[int | None, Query(gt=0, le=1_000_000)]


def _executor(request: Request) -> SqlExecutor:
    executor: SqlExecutor = request.app.state.sql_executor
    return executor


def get_sales_dashboard_service(request: Request) -> SalesDashboardService:
    return SalesDashboardService(_executor(request))


def get_hr_dashboard_service(request: Request) -> HrDashboardService:
    return HrDashboardService(_executor(request))


def get_purchasing_dashboard_service(request: Request) -> PurchasingDashboardService:
    return PurchasingDashboardService(_executor(request))


def get_overview_service(request: Request) -> OverviewService:
    return OverviewService(_executor(request))


SalesService = Annotated[SalesDashboardService, Depends(get_sales_dashboard_service)]
HrService = Annotated[HrDashboardService, Depends(get_hr_dashboard_service)]
PurchasingService = Annotated[PurchasingDashboardService, Depends(get_purchasing_dashboard_service)]
Overview = Annotated[OverviewService, Depends(get_overview_service)]


# --- Overview ----------------------------------------------------------------------------------


@router.get("/overview", response_model=OverviewDashboard)
async def overview(principal: DepartmentReader, service: Overview) -> OverviewDashboard:
    try:
        return await service.overview(principal)
    except _SERVICE_ERRORS as exc:
        raise _to_http_error(exc) from exc


# --- Sales -------------------------------------------------------------------------------------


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
    start_date: StartDate = None,
    end_date: EndDate = None,
    territory_id: OptionalId = None,
    category_id: OptionalId = None,
) -> SalesDashboard:
    _validate_period(start_date, end_date)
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


# --- Purchasing --------------------------------------------------------------------------------


@router.get("/purchasing/filters", response_model=PurchasingFilterOptions)
async def purchasing_filter_options(
    principal: PurchasingReader, service: PurchasingService
) -> PurchasingFilterOptions:
    try:
        return await service.filter_options(principal)
    except _SERVICE_ERRORS as exc:
        raise _to_http_error(exc) from exc


@router.get("/purchasing/summary", response_model=PurchasingDashboard)
async def purchasing_summary(
    principal: PurchasingReader,
    service: PurchasingService,
    start_date: StartDate = None,
    end_date: EndDate = None,
    vendor_id: OptionalId = None,
    category_id: OptionalId = None,
) -> PurchasingDashboard:
    _validate_period(start_date, end_date)
    try:
        return await service.summary(
            principal,
            start=start_date,
            end=end_date,
            vendor_id=vendor_id,
            category_id=category_id,
        )
    except _SERVICE_ERRORS as exc:
        raise _to_http_error(exc) from exc


# --- Human Resources ---------------------------------------------------------------------------


@router.get("/hr/filters", response_model=HrFilterOptions)
async def hr_filter_options(principal: HrReader, service: HrService) -> HrFilterOptions:
    try:
        return await service.filter_options(principal)
    except _SERVICE_ERRORS as exc:
        raise _to_http_error(exc) from exc


@router.get("/hr/summary", response_model=HrDashboard)
async def hr_summary(
    principal: HrReader, service: HrService, department_id: OptionalId = None
) -> HrDashboard:
    try:
        return await service.summary(principal, department_id=department_id)
    except _SERVICE_ERRORS as exc:
        raise _to_http_error(exc) from exc


# --- Helpers -----------------------------------------------------------------------------------


def _validate_period(start_date: date | None, end_date: date | None) -> None:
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


_SERVICE_ERRORS = (
    DashboardAccessDeniedError,
    DataSourceUnavailableError,
    QueryExecutionError,
    NoDataError,
)


def _to_http_error(exc: Exception) -> HTTPException:
    """Map known service errors to generic HTTP errors. Anything else reaches the 500 handler."""
    if isinstance(exc, DashboardAccessDeniedError):
        return HTTPException(status.HTTP_403_FORBIDDEN, "Forbidden")
    if isinstance(exc, DataSourceUnavailableError):
        logger.warning("Dashboard requested but no usable SQL Server is configured")
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Data source is unavailable")
    if isinstance(exc, QueryExecutionError):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Data source error")
    return HTTPException(status.HTTP_404_NOT_FOUND, "No data available")
