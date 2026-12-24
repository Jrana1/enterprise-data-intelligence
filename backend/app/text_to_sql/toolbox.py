"""User-aware SQL tools (Vanna's ``RunSqlTool`` and memory tools, with the caller in every call).

Every tool takes the authenticated principal and the department and re-derives the caller's
visible catalog, so a tool call can never reach a table, column or memory item the caller may not
read, whatever the model asks for. Generated SQL is validated (SQLGlot) and only then executed by
the central read-only executor, optionally impersonating a least-privileged database user.
"""

import asyncio
import base64
import datetime as dt
import logging
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from app.config import DatabaseSettings, TextToSqlSettings
from app.database.executor import ImpersonatingSqlExecutor, QueryExecutionError
from app.security.permissions import Department, Permission, Principal
from app.text_to_sql.catalog import DepartmentCatalog
from app.text_to_sql.memory import MemoryContext, SqlMemoryStore
from app.text_to_sql.training import (
    MemoryItem,
    MemoryKind,
    TrainingError,
    catalog_items,
    pending_item,
    permission_levels,
    required_permission_for_sql,
)
from app.text_to_sql.validator import SqlValidationError, validate_sql

logger = logging.getLogger(__name__)

JsonValue = str | int | float | bool | None

# Hints for standard SQLSTATE classes; never database message text.
SQLSTATE_HINTS: Mapping[str, str] = {
    "42S02": "a table or view name is invalid",
    "42S22": "a column name is invalid or ambiguous",
    "42000": "syntax error or an object the query may not read",
    "22012": "division by zero; use NULLIF(divisor, 0)",
    "22003": "numeric overflow; cast to a larger type (e.g. decimal(19, 4) or bigint)",
    "22007": "invalid date or time value or format",
    "22018": "invalid value for a type conversion",
    "HYT00": "the query timed out; simplify it or aggregate earlier",
    "HY008": "the query was cancelled (timeout); simplify it",
    "37000": "syntax error",
}


# Database-level permissions a reader must not hold (direct grants or via roles).
_RISKY_DATABASE_PERMISSIONS = (
    "ALTER",
    "CONTROL",
    "CREATE",
    "INSERT",
    "UPDATE",
    "DELETE",
    "EXECUTE",
    "TAKE OWNERSHIP",
    "IMPERSONATE",
    "BACKUP",
    "ADMINISTER",
    "KILL",
    "UNMASK",
)


class SqlToolError(Exception):
    """A tool call failed; ``code`` and ``message`` are safe to return to the model."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class LeastPrivilegeError(RuntimeError):
    """The database identity used for generated SQL has more than read rights."""


@dataclass(frozen=True)
class SqlRun:
    """A successful execution of validated SQL."""

    sql: str
    columns: list[str]
    rows: list[list[JsonValue]]
    truncated: bool
    tables: tuple[str, ...]
    duration_ms: int
    # Weakest permission under which the SQL validates; later readers of the result need it.
    required_permission: Permission | None = None


def to_json_value(value: Any, max_chars: int = 1000) -> JsonValue:
    if isinstance(value, str):
        return value if len(value) <= max_chars else value[:max_chars] + "…"
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if value == value else None  # NaN -> null
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes | bytearray):
        return f"<{len(value)} bytes>" if len(value) > 48 else base64.b64encode(value).decode()
    return to_json_value(str(value), max_chars)


class SqlToolbox:
    def __init__(
        self,
        catalogs: Mapping[Department, DepartmentCatalog],
        executor: ImpersonatingSqlExecutor,
        memory: SqlMemoryStore | None,
        settings: TextToSqlSettings,
        database: DatabaseSettings,
    ) -> None:
        self._catalogs = catalogs
        self._executor = executor
        self._memory = memory
        self._settings = settings
        self._max_rows = min(settings.max_result_rows, database.max_result_rows)
        # Catalog items with computed permissions (notes and fallback examples per caller).
        self._items = {d: catalog_items(c) for d, c in catalogs.items()}

    @property
    def settings(self) -> TextToSqlSettings:
        return self._settings

    def catalog_for(self, department: Department, principal: Principal) -> DepartmentCatalog:
        """The department catalog restricted to what the caller may read."""
        return self._catalogs[department].visible_to(principal)

    async def verify_least_privilege(self) -> None:
        """Fails unless generated SQL runs without owner/write/DDL rights (checked at start-up)."""
        result = await self._executor.fetch_all(
            text(
                "SELECT IS_ROLEMEMBER('db_owner') AS is_owner, "
                "IS_ROLEMEMBER('db_datawriter') AS is_writer, "
                "IS_ROLEMEMBER('db_ddladmin') AS is_ddl_admin, "
                "IS_ROLEMEMBER('db_denydatawriter') AS denies_writes"
            ),
            max_rows=1,
            execute_as=self._settings.execute_as_user,
        )
        row = result.rows[0] if result.rows else {}
        if row.get("is_owner") or row.get("is_writer") or row.get("is_ddl_admin"):
            raise LeastPrivilegeError(
                "the database user for generated SQL can write or change the schema; configure a "
                "read-only user (EDI_TEXT_TO_SQL__EXECUTE_AS_USER or a reader DSN)"
            )
        if not row.get("denies_writes"):
            raise LeastPrivilegeError(
                "the database user for generated SQL is not db_denydatawriter"
            )
        granted = await self._executor.fetch_all(
            text("SELECT permission_name FROM fn_my_permissions(NULL, 'DATABASE')"),
            max_rows=500,
            execute_as=self._settings.execute_as_user,
        )
        names = {str(r.get("permission_name", "")).upper() for r in granted.rows}
        risky = sorted(n for n in names if n.startswith(_RISKY_DATABASE_PERMISSIONS))
        if risky:
            raise LeastPrivilegeError(
                f"the database user for generated SQL holds database permissions {risky}; "
                "grant only CONNECT and SELECT on the department schemas"
            )

    async def run_sql(self, sql: str, department: Department, principal: Principal) -> SqlRun:
        catalog = self.catalog_for(department, principal)
        try:
            validated = validate_sql(sql, catalog.sql_policy(), max_rows=self._max_rows)
        except SqlValidationError as exc:
            raise SqlToolError(f"rejected:{exc.rule.value}", exc.detail) from exc
        started = time.perf_counter()
        try:
            # ":" would start a bind parameter in SQLAlchemy text(); the SQL has none.
            result = await self._executor.fetch_all(
                text(validated.sql.replace(":", r"\:")),
                max_rows=self._max_rows,
                execute_as=self._settings.execute_as_user,
            )
        except ValueError as exc:  # first-line statement guard of the executor
            raise SqlToolError("rejected:statement_guard", str(exc)) from exc
        except QueryExecutionError as exc:
            hint = SQLSTATE_HINTS.get(exc.sqlstate or "", "the database could not run the query")
            raise SqlToolError(f"database_error:{exc.sqlstate or 'unknown'}", hint) from exc
        columns = list(result.columns)
        limit = self._settings.max_cell_chars
        rows = [[to_json_value(value, limit) for value in record] for record in result.records]
        try:
            required, _ = required_permission_for_sql(validated.sql, self._catalogs[department])
        except TrainingError:  # validates only for the caller's combination: use the strictest
            required = permission_levels(department)[-1]
        return SqlRun(
            sql=validated.sql,
            required_permission=required,
            columns=columns,
            rows=rows,
            truncated=result.truncated,
            tables=validated.tables,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )

    def describe_tables(
        self, tables: Sequence[str], department: Department, principal: Principal
    ) -> str:
        catalog = self.catalog_for(department, principal)
        by_name = {name.lower(): name for name in catalog.tables}
        parts = []
        for requested in tables[:10]:
            name = by_name.get(requested.strip().strip("[]").lower())
            parts.append(catalog.ddl(name) if name else f"-- {requested}: not available")
        if any(part.endswith(": not available") for part in parts):
            parts.append(
                "-- Unavailable tables do not exist or may not be read; do not retry them."
            )
        return "\n\n".join(parts)

    def notes_for(self, department: Department, principal: Principal) -> list[str]:
        """Glossary and documentation notes the caller may read (all of them: they are short)."""
        return [
            item.content
            for item in self._items[department]
            if item.kind is MemoryKind.DOCUMENTATION
            and item.required_permission in principal.permissions
        ]

    def catalog_examples_for(
        self, department: Department, principal: Principal
    ) -> list[MemoryItem]:
        """Reviewed examples the caller may read; used when the memory index is unavailable."""
        return [
            item
            for item in self._items[department]
            if item.kind is MemoryKind.QUESTION_SQL
            and item.required_permission in principal.permissions
        ][: self._settings.examples_k]

    async def retrieve(
        self, question: str, department: Department, principal: Principal
    ) -> MemoryContext:
        if self._memory is None:
            return MemoryContext()
        return await self._memory.retrieve(question, department, principal)

    async def search_examples(
        self, query: str, department: Department, principal: Principal
    ) -> list[MemoryItem]:
        if self._memory is None:
            return []
        try:
            return await self._memory.search_examples(
                query, department, principal, top=self._settings.examples_k
            )
        except Exception as exc:  # search outage: the agent continues without more examples
            logger.warning("SQL memory search failed", extra={"error": type(exc).__name__})
            raise SqlToolError("memory_unavailable", "no more examples available") from exc

    async def save_pending(
        self, question: str, sql: str, department: Department, user_key: str
    ) -> bool:
        """Stores a successful query for review; never fails the answer."""
        if self._memory is None or not self._settings.save_pending:
            return False
        try:
            item = pending_item(question, sql, self._catalogs[department], user_key)
            async with asyncio.timeout(15):
                return await self._memory.save_pending(
                    item, daily_limit=self._settings.pending_per_user_per_day
                )
        except (TrainingError, ValueError, OSError, TimeoutError) as exc:
            logger.warning("Pending SQL memory not saved", extra={"error": type(exc).__name__})
        except Exception as exc:  # search outage or missing write permission
            logger.warning("Pending SQL memory not saved", extra={"error": type(exc).__name__})
        return False
