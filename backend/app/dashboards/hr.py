"""Human Resources dashboard over AdventureWorks ``HumanResources``.

Non-sensitive workforce analytics (headcount, departments, tenure, hiring, shifts) need
``hr:read``. Pay and gender are sensitive per ``docs/architecture/security.md``: those queries are
only executed for principals with ``hr:sensitive:read``, and pay averages for groups smaller than
``MIN_GROUP_SIZE`` are suppressed so individual pay cannot be inferred. No names, national IDs,
logins, birth dates or marital status are read.

AdventureWorks has no termination records (every employee is current), so tenure is measured to
the HR data reference date (latest hire or department assignment) rather than to today.
"""

import asyncio
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import text

from app.dashboards import common
from app.dashboards.common import (
    DATA_SOURCE,
    RECOMPILE,
    DepartmentOverview,
    Kpi,
    KpiDefinition,
    NoDataError,
    TrendPoint,
    as_date,
    authorize,
    money,
    ratio,
)
from app.database.executor import SqlExecutor
from app.security.permissions import Department, Permission, Principal

MIN_GROUP_SIZE = 5
GENDER_CATEGORIES = ("Male", "Female")


class DepartmentHeadcount(BaseModel):
    department_id: int
    department: str
    department_group: str
    headcount: int
    average_tenure_years: float


class GroupHeadcount(BaseModel):
    department_group: str
    headcount: int


class YearCount(BaseModel):
    year: int
    hires: int


class ShiftHeadcount(BaseModel):
    shift: str
    headcount: int


class DepartmentPay(BaseModel):
    department_id: int
    department: str
    headcount: int
    # None when the group is smaller than MIN_GROUP_SIZE (suppressed for privacy).
    average_hourly_rate: float | None
    suppressed: bool


class GenderCount(BaseModel):
    gender: str
    headcount: int


class HrSensitiveInsights(BaseModel):
    min_group_size: int
    pay_by_department: list[DepartmentPay]
    # Empty and suppressed when any gender group is smaller than min_group_size.
    gender_split: list[GenderCount]
    gender_suppressed: bool


class HrDashboard(BaseModel):
    as_of: date
    department_id: int | None
    kpis: list[Kpi]
    by_department: list[DepartmentHeadcount]
    by_group: list[GroupHeadcount]
    hires_by_year: list[YearCount]
    by_shift: list[ShiftHeadcount]
    # Present only for principals with hr:sensitive:read.
    sensitive: HrSensitiveInsights | None
    sensitive_access: bool
    data_source: str
    generated_at: datetime


class DepartmentOption(BaseModel):
    id: int
    name: str
    department_group: str


class HrFilterOptions(BaseModel):
    departments: list[DepartmentOption]
    as_of: date
    data_source: str


_KPI_DEFINITIONS: Mapping[str, KpiDefinition] = {
    "headcount": KpiDefinition(
        label="Headcount",
        higher_is_better=None,
        unit="count",
        definition="Current employees, assigned to their current department.",
    ),
    "departments": KpiDefinition(
        label="Departments",
        unit="count",
        higher_is_better=None,
        definition="Departments with at least one employee.",
    ),
    "average_tenure": KpiDefinition(
        label="Average tenure",
        higher_is_better=None,
        unit="years",
        definition="Average years from hire date to the HR data reference date "
        "(latest hire or department assignment in the data).",
    ),
    "salaried_share": KpiDefinition(
        label="Salaried share",
        higher_is_better=None,
        unit="percent",
        definition="Share of employees in salaried (exempt) positions; the rest are hourly.",
    ),
    "new_hires": KpiDefinition(
        label="New hires (12 months)",
        higher_is_better=None,
        unit="count",
        definition="Employees hired in the 12 months up to the reference date, compared with "
        "the 12 months before.",
    ),
}
_OVERVIEW_KPIS = ("headcount", "departments", "average_tenure")

# Current department per employee; ROW_NUMBER guards against overlapping open assignments.
_STAFF = """
WITH current_assignment AS (
  SELECT h.BusinessEntityID, h.DepartmentID, h.ShiftID,
         ROW_NUMBER() OVER (PARTITION BY h.BusinessEntityID ORDER BY h.StartDate DESC) AS rn
  FROM HumanResources.EmployeeDepartmentHistory AS h
  WHERE h.EndDate IS NULL
), staff AS (
  SELECT e.BusinessEntityID, e.HireDate, e.SalariedFlag,
         d.DepartmentID AS department_id, d.Name AS department, d.GroupName AS department_group,
         s.Name AS shift
  FROM HumanResources.Employee AS e
  JOIN current_assignment AS ca ON ca.BusinessEntityID = e.BusinessEntityID AND ca.rn = 1
  JOIN HumanResources.Department AS d ON d.DepartmentID = ca.DepartmentID
  JOIN HumanResources.Shift AS s ON s.ShiftID = ca.ShiftID
  WHERE e.CurrentFlag = 1
    AND (CAST(:department_id AS int) IS NULL OR d.DepartmentID = :department_id)
)
"""

_KPI_SQL = text(
    _STAFF
    + """
SELECT COUNT(*) AS headcount,
       COUNT(DISTINCT department_id) AS departments,
       AVG(CAST(DATEDIFF(day, HireDate, :as_of) AS float)) / 365.25 AS average_tenure_years,
       SUM(CASE WHEN SalariedFlag = 1 THEN 1 ELSE 0 END) AS salaried,
       SUM(CASE WHEN HireDate > :year_ago AND HireDate <= :as_of THEN 1 ELSE 0 END) AS new_hires,
       SUM(CASE WHEN HireDate > :two_years_ago AND HireDate <= :year_ago THEN 1 ELSE 0 END)
         AS previous_new_hires
FROM staff
"""
    + RECOMPILE
)

_DEPARTMENT_SQL = text(
    _STAFF
    + """
SELECT department_id, department, department_group, COUNT(*) AS headcount,
       AVG(CAST(DATEDIFF(day, HireDate, :as_of) AS float)) / 365.25 AS average_tenure_years
FROM staff
GROUP BY department_id, department, department_group
ORDER BY headcount DESC, department
"""
    + RECOMPILE
)

_HIRES_SQL = text(
    _STAFF
    + """
SELECT YEAR(HireDate) AS hire_year, COUNT(*) AS hires
FROM staff
GROUP BY YEAR(HireDate)
ORDER BY hire_year
"""
    + RECOMPILE
)

_SHIFT_SQL = text(
    _STAFF
    + """
SELECT shift, COUNT(*) AS headcount
FROM staff
GROUP BY shift
ORDER BY headcount DESC
"""
    + RECOMPILE
)

# Sensitive: executed only for hr:sensitive:read. Latest pay rate per employee.
_PAY_SQL = text(
    _STAFF  # noqa: S608 - constant SQL fragments only; values are bound parameters
    + """
, current_pay AS (
  SELECT ph.BusinessEntityID, ph.Rate,
         ROW_NUMBER() OVER (PARTITION BY ph.BusinessEntityID ORDER BY ph.RateChangeDate DESC) AS rn
  FROM HumanResources.EmployeePayHistory AS ph
)
SELECT st.department_id, st.department, COUNT(*) AS headcount, AVG(cp.Rate) AS average_rate
FROM staff AS st
JOIN current_pay AS cp ON cp.BusinessEntityID = st.BusinessEntityID AND cp.rn = 1
GROUP BY st.department_id, st.department
ORDER BY headcount DESC, st.department
"""
    + RECOMPILE
)

_GENDER_SQL = text(
    _STAFF
    + """
SELECT CASE e.Gender WHEN 'F' THEN 'Female' WHEN 'M' THEN 'Male' ELSE 'Not specified' END
         AS gender,
       COUNT(*) AS headcount
FROM staff AS st
JOIN HumanResources.Employee AS e ON e.BusinessEntityID = st.BusinessEntityID
GROUP BY e.Gender
ORDER BY headcount DESC
"""
    + RECOMPILE
)

_AS_OF_SQL = text(
    """
SELECT MAX(x.d) AS as_of
FROM (
  SELECT MAX(HireDate) AS d FROM HumanResources.Employee
  UNION ALL
  SELECT MAX(StartDate) FROM HumanResources.EmployeeDepartmentHistory
) AS x
"""
)

_DEPARTMENT_OPTIONS_SQL = text(
    "SELECT DepartmentID AS id, Name AS name, GroupName AS department_group "
    "FROM HumanResources.Department ORDER BY GroupName, Name"
)


class HrDashboardService:
    def __init__(self, executor: SqlExecutor) -> None:
        self._executor = executor

    async def filter_options(self, principal: Principal) -> HrFilterOptions:
        authorize(principal, Permission.HR_READ)
        departments, as_of = await asyncio.gather(
            self._executor.fetch_all(_DEPARTMENT_OPTIONS_SQL), self.reference_date()
        )
        return HrFilterOptions(
            departments=[DepartmentOption(**row) for row in departments.rows],
            as_of=as_of,
            data_source=DATA_SOURCE,
        )

    async def summary(
        self, principal: Principal, *, department_id: int | None = None
    ) -> HrDashboard:
        authorize(principal, Permission.HR_READ)
        as_of = await self.reference_date()
        params = _params(as_of, department_id)
        sensitive_access = principal.has(Permission.HR_SENSITIVE_READ)
        kpis, departments, hires, shifts = await asyncio.gather(
            self._executor.fetch_all(_KPI_SQL, params),
            self._executor.fetch_all(_DEPARTMENT_SQL, params),
            self._executor.fetch_all(_HIRES_SQL, params),
            self._executor.fetch_all(_SHIFT_SQL, params),
        )
        sensitive = await self._sensitive(params) if sensitive_access else None
        by_department = [
            DepartmentHeadcount(
                department_id=row["department_id"],
                department=row["department"],
                department_group=row["department_group"],
                headcount=int(row["headcount"]),
                average_tenure_years=_years(row["average_tenure_years"]),
            )
            for row in departments.rows
        ]
        return HrDashboard(
            as_of=as_of,
            department_id=department_id,
            kpis=build_kpis(kpis.rows),
            by_department=by_department,
            by_group=group_headcount(by_department),
            hires_by_year=build_hires_by_year(hires.rows),
            by_shift=[
                ShiftHeadcount(shift=row["shift"], headcount=int(row["headcount"]))
                for row in shifts.rows
            ],
            sensitive=sensitive,
            sensitive_access=sensitive_access,
            data_source=DATA_SOURCE,
            generated_at=datetime.now(UTC),
        )

    async def overview(self, principal: Principal) -> DepartmentOverview:
        authorize(principal, Permission.HR_READ)
        as_of = await self.reference_date()
        params = _params(as_of, None)
        kpis, hires = await asyncio.gather(
            self._executor.fetch_all(_KPI_SQL, params),
            self._executor.fetch_all(_HIRES_SQL, params),
        )
        return DepartmentOverview(
            department=Department.HR,
            title="Human Resources",
            period=None,
            kpis=[k for k in build_kpis(kpis.rows) if k.id in _OVERVIEW_KPIS],
            trend=[
                TrendPoint(period=str(point.year), value=point.hires)
                for point in build_hires_by_year(hires.rows)
            ],
            trend_label="Hires per year",
            trend_unit="count",
        )

    async def reference_date(self) -> date:
        result = await self._executor.fetch_all(_AS_OF_SQL)
        value = result.rows[0].get("as_of") if result.rows else None
        if value is None:
            raise NoDataError("No HR data found")
        return as_date(value)

    async def _sensitive(self, params: Mapping[str, Any]) -> HrSensitiveInsights:
        # The gender split is always company-wide: a department-level split would let users
        # reveal individuals in single-gender teams or by differencing filtered/unfiltered views.
        pay, gender = await asyncio.gather(
            self._executor.fetch_all(_PAY_SQL, params),
            self._executor.fetch_all(_GENDER_SQL, {**params, "department_id": None}),
        )
        genders = build_gender_split(gender.rows)
        gender_suppressed = any(g.headcount < MIN_GROUP_SIZE for g in genders)
        return HrSensitiveInsights(
            min_group_size=MIN_GROUP_SIZE,
            pay_by_department=build_pay(pay.rows),
            gender_split=[] if gender_suppressed else genders,
            gender_suppressed=gender_suppressed,
        )


def _params(as_of: date, department_id: int | None) -> dict[str, Any]:
    return {
        "as_of": as_of,
        "year_ago": as_of - timedelta(days=365),
        "two_years_ago": as_of - timedelta(days=730),
        "department_id": department_id,
    }


def _years(value: float | None) -> float:
    return round(float(value or 0), 1)


def build_kpis(rows: Sequence[Mapping[str, Any]]) -> list[Kpi]:
    row = rows[0] if rows else {}
    headcount = int(row.get("headcount") or 0)
    current = {
        "headcount": float(headcount),
        "departments": float(int(row.get("departments") or 0)),
        "average_tenure": _years(row.get("average_tenure_years")),
        "salaried_share": ratio(row.get("salaried"), headcount),
        "new_hires": float(int(row.get("new_hires") or 0)),
    }
    kpis = common.build_kpis(_KPI_DEFINITIONS, current, None)
    # Only hiring has a meaningful prior period: the data has no termination records.
    for kpi in kpis:
        if kpi.id == "new_hires":
            kpi.previous_value = float(int(row.get("previous_new_hires") or 0))
    return kpis


def group_headcount(departments: Sequence[DepartmentHeadcount]) -> list[GroupHeadcount]:
    totals: dict[str, int] = {}
    for department in departments:
        totals[department.department_group] = (
            totals.get(department.department_group, 0) + department.headcount
        )
    return [
        GroupHeadcount(department_group=group, headcount=count)
        for group, count in sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    ]


def build_hires_by_year(rows: Sequence[Mapping[str, Any]]) -> list[YearCount]:
    """Every year between the first and last hire; years without hires are real zeros."""
    found = {int(row["hire_year"]): int(row["hires"]) for row in rows}
    if not found:
        return []
    return [YearCount(year=y, hires=found.get(y, 0)) for y in range(min(found), max(found) + 1)]


def build_gender_split(rows: Sequence[Mapping[str, Any]]) -> list[GenderCount]:
    """Counts for every expected category, including empty ones, so a missing group (count 0)
    also triggers suppression instead of silently revealing a single-gender population."""
    counts = {row["gender"]: int(row["headcount"]) for row in rows}
    categories = [*GENDER_CATEGORIES, *(g for g in counts if g not in GENDER_CATEGORIES)]
    return [GenderCount(gender=g, headcount=counts.get(g, 0)) for g in categories]


def build_pay(rows: Sequence[Mapping[str, Any]]) -> list[DepartmentPay]:
    result: list[DepartmentPay] = []
    for row in rows:
        headcount = int(row["headcount"])
        suppressed = headcount < MIN_GROUP_SIZE
        result.append(
            DepartmentPay(
                department_id=row["department_id"],
                department=row["department"],
                headcount=headcount,
                average_hourly_rate=None if suppressed else money(row["average_rate"]),
                suppressed=suppressed,
            )
        )
    return result
