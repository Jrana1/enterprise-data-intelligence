"""Role-based access control expressed as code.

Security boundaries are enforced here and in downstream services, never by an LLM.
Unknown roles grant nothing (deny by default).
"""

from collections.abc import Iterable, Mapping
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Department(StrEnum):
    SALES = "SALES"
    HR = "HR"
    PURCHASING = "PURCHASING"


class Permission(StrEnum):
    SALES_READ = "sales:read"
    HR_READ = "hr:read"
    HR_SENSITIVE_READ = "hr:sensitive:read"
    PURCHASING_READ = "purchasing:read"
    CROSS_DEPARTMENT = "analytics:cross_department"
    KNOWLEDGE_MANAGE = "knowledge:manage"
    MONITORING_READ = "monitoring:read"
    # See the SQL behind database answers (Vanna's admin-only SQL view). Grants no data access.
    SQL_VIEW = "sql:view"


DEPARTMENT_READ_PERMISSION: Mapping[Department, Permission] = {
    Department.SALES: Permission.SALES_READ,
    Department.HR: Permission.HR_READ,
    Department.PURCHASING: Permission.PURCHASING_READ,
}

ROLE_PERMISSIONS: Mapping[str, frozenset[Permission]] = {
    "sales_analyst": frozenset({Permission.SALES_READ}),
    "hr_analyst": frozenset({Permission.HR_READ}),
    "hr_manager": frozenset({Permission.HR_READ, Permission.HR_SENSITIVE_READ}),
    "purchasing_analyst": frozenset({Permission.PURCHASING_READ}),
    "executive": frozenset(
        {
            Permission.SALES_READ,
            Permission.HR_READ,
            Permission.PURCHASING_READ,
            Permission.CROSS_DEPARTMENT,
        }
    ),
    "knowledge_admin": frozenset({Permission.KNOWLEDGE_MANAGE}),
    "platform_admin": frozenset({Permission.MONITORING_READ, Permission.SQL_VIEW}),
}


class Principal(BaseModel):
    """Authenticated caller. Built only from a verified token."""

    model_config = ConfigDict(frozen=True)

    subject: str
    username: str | None = None
    email: str | None = None
    roles: frozenset[str] = frozenset()

    @property
    def permissions(self) -> frozenset[Permission]:
        return permissions_for_roles(self.roles)

    def has(self, permission: Permission) -> bool:
        return permission in self.permissions

    @property
    def departments(self) -> frozenset[Department]:
        return frozenset(d for d, p in DEPARTMENT_READ_PERMISSION.items() if self.has(p))

    def can_access_departments(self, departments: Iterable[Department]) -> bool:
        """True only if every department is readable and, for >1, cross-department is granted."""
        requested = frozenset(departments)
        if not requested:
            return False
        if not requested <= self.departments:
            return False
        return len(requested) == 1 or self.has(Permission.CROSS_DEPARTMENT)


def permissions_for_roles(roles: Iterable[str]) -> frozenset[Permission]:
    granted: set[Permission] = set()
    for role in roles:
        granted |= ROLE_PERMISSIONS.get(role, frozenset())
    return frozenset(granted)
