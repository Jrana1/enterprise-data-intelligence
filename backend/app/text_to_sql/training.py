"""Training items for the SQL agent memory (like Vanna's ``train(ddl=, documentation=, sql=)``).

Items are derived from the department catalogs. Every item gets the permission a caller needs to
retrieve it, computed in code rather than declared:

- ``question_sql``: the example SQL is validated against the department's base allowlist; if it
  needs more (e.g. pay history), against the allowlist of each extra permission.
- ``ddl`` / ``documentation``: a table or note that only exists in a permission-gated view of the
  catalog, or mentions a gated table or column, needs that permission.

Retrieval only ranks items; the DDL shown to the model is rendered from the caller's visible
catalog, so a stored text can never reveal hidden columns.
"""

import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum

from app.security.permissions import (
    DEPARTMENT_READ_PERMISSION,
    ROLE_PERMISSIONS,
    Department,
    Permission,
    Principal,
)
from app.text_to_sql.catalog import (
    DEPARTMENT_EXTRA_PERMISSIONS,
    DepartmentCatalog,
)
from app.text_to_sql.validator import SqlValidationError, validate_sql


class MemoryKind(StrEnum):
    QUESTION_SQL = "question_sql"
    DDL = "ddl"
    DOCUMENTATION = "documentation"


class MemoryStatus(StrEnum):
    APPROVED = "approved"
    PENDING = "pending"
    REJECTED = "rejected"


class MemorySource(StrEnum):
    CATALOG = "catalog"
    USER = "user"


@dataclass(frozen=True)
class MemoryItem:
    id: str
    kind: MemoryKind
    department: Department
    required_permission: Permission
    status: MemoryStatus
    source: MemorySource
    title: str
    content: str
    sql: str = ""
    tables: tuple[str, ...] = ()
    created_by: str = ""

    @property
    def embedding_text(self) -> str:
        return (
            self.content
            if self.kind is MemoryKind.QUESTION_SQL
            else f"{self.title}\n{self.content}"
        )


class TrainingError(ValueError):
    """A catalog example does not validate for any permission level."""


def item_id(*parts: str) -> str:
    return hashlib.sha256(":".join(parts).encode()).hexdigest()[:40]


def normalize_question(question: str) -> str:
    return " ".join(question.lower().split())


def permission_levels(department: Department) -> list[Permission]:
    """Department read permission first, then the stricter extra permissions."""
    return [
        DEPARTMENT_READ_PERMISSION[department],
        *sorted(DEPARTMENT_EXTRA_PERMISSIONS[department]),
    ]


def principal_for(department: Department, permission: Permission) -> Principal:
    """Synthetic principal holding the department's read permission plus ``permission``."""
    wanted = {DEPARTMENT_READ_PERMISSION[department], permission}
    roles = {
        role
        for role, granted in ROLE_PERMISSIONS.items()
        if granted & wanted and DEPARTMENT_READ_PERMISSION[department] in granted
    }
    # The role set must cover all wanted permissions; pick the minimal combination.
    for role in sorted(roles, key=lambda r: len(ROLE_PERMISSIONS[r])):
        if wanted <= ROLE_PERMISSIONS[role]:
            return Principal(subject=f"training:{department.value}", roles=frozenset({role}))
    raise TrainingError(f"no role grants {sorted(wanted)}")


def required_permission_for_sql(
    sql: str, catalog: DepartmentCatalog, *, max_rows: int = 1000
) -> tuple[Permission, tuple[str, ...]]:
    """The weakest permission level under which ``sql`` validates, and the tables it reads."""
    last_error: SqlValidationError | None = None
    for permission in permission_levels(catalog.department):
        allowlist = catalog.visible_to(
            principal_for(catalog.department, permission)
        ).column_allowlist()
        try:
            validated = validate_sql(sql, allowlist, max_rows=max_rows)
        except SqlValidationError as exc:
            last_error = exc
            continue
        return permission, validated.tables
    raise TrainingError(f"SQL does not validate for {catalog.department}: {last_error}")


def _gated_names(catalog: DepartmentCatalog) -> dict[str, Permission]:
    """Table and column names that exist only above the base permission level."""
    base = catalog.visible_to(
        principal_for(catalog.department, permission_levels(catalog.department)[0])
    )
    gated: dict[str, Permission] = {}
    for permission in permission_levels(catalog.department)[1:]:
        view = catalog.visible_to(principal_for(catalog.department, permission))
        for table, spec in view.tables.items():
            base_columns = base.tables[table].columns if table in base.tables else {}
            if table not in base.tables:
                gated.setdefault(table.split(".")[-1].lower(), permission)
            for column in spec.columns:
                if column not in base_columns:
                    gated.setdefault(column.lower(), permission)
    return gated


def _text_permission(
    text: str, gated: dict[str, Permission], levels: list[Permission]
) -> Permission:
    """The strictest level of any gated table or column named in `text`."""
    words = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)}
    hits = [levels.index(permission) for name, permission in gated.items() if name in words]
    return levels[max(hits)] if hits else levels[0]


def catalog_items(catalog: DepartmentCatalog) -> list[MemoryItem]:
    department = catalog.department
    levels = permission_levels(department)
    gated = _gated_names(catalog)
    items: list[MemoryItem] = []

    for example in catalog.examples:
        permission, tables = required_permission_for_sql(example.sql, catalog)
        items.append(
            MemoryItem(
                id=item_id("q", department.value, normalize_question(example.question)),
                kind=MemoryKind.QUESTION_SQL,
                department=department,
                required_permission=permission,
                status=MemoryStatus.APPROVED,
                source=MemorySource.CATALOG,
                title=example.question,
                content=example.question,
                sql=example.sql,
                tables=tables,
            )
        )

    seen_tables: set[str] = set()
    for permission in levels:
        view = catalog.visible_to(principal_for(department, permission))
        for table in view.tables:
            ddl = view.ddl(table)
            # One item per table and level, unless the columns are the same as at a lower level.
            key = f"{table}:{ddl}"
            if key in seen_tables:
                continue
            seen_tables.add(key)
            items.append(
                MemoryItem(
                    id=item_id("ddl", department.value, permission.value, table.lower()),
                    kind=MemoryKind.DDL,
                    department=department,
                    required_permission=permission,
                    status=MemoryStatus.APPROVED,
                    source=MemorySource.CATALOG,
                    title=table,
                    content=ddl,
                    tables=(table.lower(),),
                )
            )

    notes = [f"{term}: {meaning}" for term, meaning in catalog.glossary.items()]
    notes += list(catalog.documentation)
    for note in notes:
        items.append(
            MemoryItem(
                id=item_id("doc", department.value, note),
                kind=MemoryKind.DOCUMENTATION,
                department=department,
                required_permission=_text_permission(note, gated, levels),
                status=MemoryStatus.APPROVED,
                source=MemorySource.CATALOG,
                title=note.split(":", 1)[0][:100],
                content=note,
            )
        )
    return items


def pending_item(
    question: str,
    sql: str,
    catalog: DepartmentCatalog,
    created_by: str,
) -> MemoryItem:
    """A successful user query, stored as a candidate that a reviewer must approve."""
    permission, tables = required_permission_for_sql(sql, catalog)
    return MemoryItem(
        id=item_id("u", catalog.department.value, normalize_question(question), sql),
        kind=MemoryKind.QUESTION_SQL,
        department=catalog.department,
        required_permission=permission,
        status=MemoryStatus.PENDING,
        source=MemorySource.USER,
        title=question[:300],
        content=question,
        sql=sql,
        tables=tables,
        created_by=created_by,
    )
