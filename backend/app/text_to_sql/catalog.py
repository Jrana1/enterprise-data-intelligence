"""Department schema catalogs for Text-to-SQL (Vanna's training data: DDL, docs, examples).

Each ``catalogs/<department>.yaml`` lists the only tables and columns that generated SQL may use
(allowlist), the permission a table or column needs beyond the department's read permission,
join relationships, a business glossary, documentation notes and reviewed question-SQL examples.

``DepartmentCatalog.visible_to(principal)`` drops everything the caller may not read, so only
permitted metadata ever reaches a prompt, the agent memory or the SQL validator's allowlist.
"""

import json
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.security.permissions import (
    DEPARTMENT_READ_PERMISSION,
    Department,
    Permission,
    Principal,
)
from app.text_to_sql.validator import SqlPolicy

CATALOG_DIR = Path(__file__).resolve().parent / "catalogs"
SCHEMA_SNAPSHOT = CATALOG_DIR / "schema_snapshot.json"
_TABLE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*\.[A-Za-z][A-Za-z0-9_]*$")
_COLUMN_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_RELATIONSHIP = re.compile(r"^\s*([\w.]+)\.(\w+)\s*=\s*([\w.]+)\.(\w+)\s*$")

# Schemas a department's catalog may reference (second line of defence next to review).
DEPARTMENT_SCHEMAS: dict[Department, frozenset[str]] = {
    Department.SALES: frozenset({"sales", "production"}),
    Department.HR: frozenset({"humanresources"}),
    Department.PURCHASING: frozenset({"purchasing", "production"}),
}
# Extra permissions that may gate tables/columns of a department.
DEPARTMENT_EXTRA_PERMISSIONS: dict[Department, frozenset[Permission]] = {
    Department.SALES: frozenset(),
    Department.HR: frozenset({Permission.HR_SENSITIVE_READ}),
    Department.PURCHASING: frozenset(),
}


class CatalogError(ValueError):
    """A catalog file is invalid."""


class ColumnSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    type: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=500)
    permission: Permission | None = None
    # Pay and personal attributes: only inside aggregates of groups of >= 5 rows.
    aggregate_only: bool = False


class TableSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    description: str = Field(default="", max_length=500)
    permission: Permission | None = None
    columns: dict[str, ColumnSpec] = Field(min_length=1)


class SqlExample(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    question: str = Field(min_length=5, max_length=500)
    sql: str = Field(min_length=10, max_length=5000)


class DepartmentCatalog(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    department: Department
    description: str = Field(min_length=1, max_length=1000)
    tables: dict[str, TableSpec] = Field(min_length=1)
    relationships: list[str] = Field(default_factory=list)
    glossary: dict[str, str] = Field(default_factory=dict)
    documentation: list[str] = Field(default_factory=list)
    examples: list[SqlExample] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        schemas = DEPARTMENT_SCHEMAS[self.department]
        allowed = DEPARTMENT_EXTRA_PERMISSIONS[self.department] | {
            DEPARTMENT_READ_PERMISSION[self.department]
        }
        for name, table in self.tables.items():
            if not _TABLE_NAME.match(name) or name.split(".")[0].lower() not in schemas:
                raise ValueError(f"{self.department}: table {name!r} not allowed for department")
            for column_name, column in table.columns.items():
                if not _COLUMN_NAME.match(column_name):
                    raise ValueError(f"{name}: invalid column name {column_name!r}")
                for permission in (table.permission, column.permission):
                    if permission is not None and permission not in allowed:
                        raise ValueError(f"{name}.{column_name}: permission {permission} invalid")
        known = {(t.lower(), c.lower()) for t, spec in self.tables.items() for c in spec.columns}
        for relationship in self.relationships:
            match = _RELATIONSHIP.match(relationship)
            if match is None:
                raise ValueError(f"invalid relationship {relationship!r}")
            left_t, left_c, right_t, right_c = match.groups()
            for pair in ((left_t, left_c), (right_t, right_c)):
                if (pair[0].lower(), pair[1].lower()) not in known:
                    raise ValueError(f"relationship {relationship!r} uses unknown column")
        return self

    def visible_to(self, principal: Principal) -> "DepartmentCatalog":
        """The catalog restricted to what ``principal`` may read (deny by default)."""
        if self.department not in principal.departments:
            raise PermissionError(f"no read access to {self.department} data")
        permissions = principal.permissions
        tables: dict[str, TableSpec] = {}
        for name, table in self.tables.items():
            if table.permission is not None and table.permission not in permissions:
                continue
            columns = {
                column_name: column
                for column_name, column in table.columns.items()
                if column.permission is None or column.permission in permissions
            }
            if columns:
                tables[name] = table.model_copy(update={"columns": columns})
        visible = {(t.lower(), c.lower()) for t, spec in tables.items() for c in spec.columns}

        def relationship_visible(relationship: str) -> bool:
            match = _RELATIONSHIP.match(relationship)
            if match is None:
                return False
            left_t, left_c, right_t, right_c = match.groups()
            return (left_t.lower(), left_c.lower()) in visible and (
                right_t.lower(),
                right_c.lower(),
            ) in visible

        return self.model_copy(
            update={
                "tables": tables,
                "relationships": [r for r in self.relationships if relationship_visible(r)],
            }
        )

    def column_allowlist(self) -> dict[str, frozenset[str]]:
        """Lower-cased ``schema.table`` -> lower-cased columns (SQL Server is case-insensitive)."""
        return {
            name.lower(): frozenset(c.lower() for c in table.columns)
            for name, table in self.tables.items()
        }

    def sql_policy(self, snapshot: Mapping[str, frozenset[str]] | None = None) -> SqlPolicy:
        """Validator policy of this (already caller-filtered) catalog."""
        known = snapshot if snapshot is not None else schema_snapshot()
        tables = {name.lower() for name in self.tables}
        return SqlPolicy(
            allowed=self.column_allowlist(),
            known={t: known[t] for t in tables if t in known},
            aggregate_only=frozenset(
                f"{name.lower()}.{column.lower()}"
                for name, table in self.tables.items()
                for column, spec in table.columns.items()
                if spec.aggregate_only
            ),
        )

    def ddl(self, table_name: str) -> str:
        """Pseudo-DDL with descriptions, as shown to the SQL model."""
        table = self.tables[table_name]
        lines = [f"-- {table.description}" if table.description else "", f"TABLE {table_name} ("]
        for column_name, column in table.columns.items():
            detail = column.description
            if column.aggregate_only:
                detail = f"{detail} Aggregates only (HAVING COUNT(*) >= 5).".strip()
            note = f"  -- {detail}" if detail else ""
            lines.append(f"  {_quote(column_name)} {column.type},{note}")
        lines.append(")")
        return "\n".join(line for line in lines if line)

    def documentation_text(self) -> str:
        glossary = "\n".join(f"- {term}: {meaning}" for term, meaning in self.glossary.items())
        notes = "\n".join(f"- {note}" for note in self.documentation)
        joins = "\n".join(f"- {r}" for r in self.relationships)
        return f"Glossary:\n{glossary}\n\nNotes:\n{notes}\n\nJoins:\n{joins}"


_RESERVED = frozenset({"group", "order", "user", "key", "level", "name", "status", "type"})


def _quote(column: str) -> str:
    return f"[{column}]" if column.lower() in _RESERVED else column


def load_catalog(department: Department, directory: Path = CATALOG_DIR) -> DepartmentCatalog:
    path = directory / f"{department.value.lower()}.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        catalog = DepartmentCatalog.model_validate(raw)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        raise CatalogError(f"{path.name}: {exc}") from exc
    if catalog.department is not department:
        raise CatalogError(f"{path.name}: declares department {catalog.department}")
    return catalog


@cache
def default_catalogs() -> dict[Department, DepartmentCatalog]:
    """All department catalogs shipped with the application (loaded once)."""
    return {department: load_catalog(department) for department in Department}


@cache
def schema_snapshot(path: Path = SCHEMA_SNAPSHOT) -> Mapping[str, frozenset[str]]:
    """All real columns (lower-case) of the catalog tables, from `schema_snapshot.json`."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))["tables"]
    except (OSError, ValueError, KeyError) as exc:
        raise CatalogError(f"{path.name}: {exc}") from exc
    return {table.lower(): frozenset(c.lower() for c in columns) for table, columns in raw.items()}
