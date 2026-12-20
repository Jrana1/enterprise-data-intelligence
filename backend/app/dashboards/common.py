"""Building blocks shared by all dashboards: periods, KPI model, money rounding, errors."""

from collections.abc import Iterator, Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel

from app.security.permissions import Department, Permission, Principal

DATA_SOURCE = "AdventureWorks2022 (Microsoft sample database, fictional data)"
CURRENCY = "USD"
DEFAULT_PERIOD_MONTHS = 12

KpiUnit = Literal["USD", "count", "years", "percent"]

# Appended to queries with optional filters (`CAST(:p AS int) IS NULL OR col = :p`): compiling for
# the actual values lets SQL Server drop the unused branches; much faster on small Azure SQL tiers.
RECOMPILE = "OPTION (RECOMPILE)\n"


class DashboardAccessDeniedError(Exception):
    """Raised when a principal reaches a service without the required permission."""


class NoDataError(Exception):
    """The source tables are empty, so no default period can be derived."""


class DateRange(BaseModel):
    start: date
    end: date


class Kpi(BaseModel):
    id: str
    label: str
    value: float
    previous_value: float | None
    unit: KpiUnit
    definition: str
    # True/False: whether an increase is favourable (drives the trend colour). None: neutral, the
    # change is shown without judging it (spend or headcount are not good or bad by themselves).
    higher_is_better: bool | None = True


class KpiDefinition(BaseModel):
    label: str
    unit: KpiUnit
    definition: str
    higher_is_better: bool | None = True


class TrendPoint(BaseModel):
    period: str  # "YYYY-MM" for monthly series, "YYYY" for yearly series
    value: float


class DepartmentOverview(BaseModel):
    """Compact, department-scoped summary for the Overview page."""

    department: Department
    title: str
    period: DateRange | None
    kpis: list[Kpi]
    trend: list[TrendPoint]
    trend_label: str
    trend_unit: KpiUnit


def authorize(principal: Principal, permission: Permission) -> None:
    """Defence in depth: the API dependency already checked this permission."""
    if not principal.has(permission):
        raise DashboardAccessDeniedError


def build_kpis(
    definitions: Mapping[str, KpiDefinition],
    current: Mapping[str, float],
    previous: Mapping[str, float] | None,
) -> list[Kpi]:
    return [
        Kpi(
            id=kpi_id,
            label=definition.label,
            value=current[kpi_id],
            previous_value=previous[kpi_id] if previous is not None else None,
            unit=definition.unit,
            definition=definition.definition,
            higher_is_better=definition.higher_is_better,
        )
        for kpi_id, definition in definitions.items()
    ]


def default_period(data_end: date, months: int = DEFAULT_PERIOD_MONTHS) -> tuple[date, date]:
    """The last ``months`` calendar months up to ``data_end`` (the first month starts on day 1)."""
    month_index = data_end.year * 12 + data_end.month - 1 - (months - 1)
    return date(month_index // 12, month_index % 12 + 1, 1), data_end


def previous_period(start: date, end: date) -> DateRange:
    """The period of equal length immediately before ``start``."""
    length = end - start
    previous_end = start - timedelta(days=1)
    return DateRange(start=previous_end - length, end=previous_end)


def iter_months(start: date, end: date) -> Iterator[tuple[int, int]]:
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def month_key(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def rows_by_month(rows: Sequence[Mapping[str, Any]]) -> dict[tuple[int, int], Mapping[str, Any]]:
    return {(int(r["order_year"]), int(r["order_month"])): r for r in rows}


def money(value: Decimal | float | int | None) -> float:
    amount = value if isinstance(value, Decimal) else Decimal(str(value or 0))
    return float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def ratio(
    numerator: Decimal | float | int | None, denominator: Decimal | float | int | None
) -> float:
    """numerator / denominator rounded to 4 decimals (0.0 when the denominator is 0)."""
    den = Decimal(str(denominator or 0))
    if den == 0:
        return 0.0
    value = Decimal(str(numerator or 0)) / den
    return float(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def as_date(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value
