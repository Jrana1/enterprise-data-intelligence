"""Central, read-only SQL Server executor.

Every SQL statement against AdventureWorks runs through :class:`ReadOnlySqlExecutor`: dashboards
today, the Text-to-SQL agents later. It applies a per-statement timeout and a row cap, never
commits, and maps driver errors to generic exceptions so database messages never reach API
responses.

The statement guard below is a cheap first line of defence for code-defined queries (single
SELECT/WITH statement, no comments, no write/exec keywords). It is NOT a SQL validator: model
generated SQL must additionally pass SQLGlot validation (Phase 3), and least privilege is enforced
by the read-only, department-scoped database login in ``EDI_DATABASE__MSSQL_DSN``.
"""

import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.elements import TextClause

from app.config import DatabaseSettings

logger = logging.getLogger(__name__)

_CACHE_MAX_ENTRIES = 512
_DATABASE_USER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_SQLSTATE = re.compile(r"^[0-9A-Z]{5}$")

_READ_ONLY_START = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
_FORBIDDEN = re.compile(
    r";|--|/\*|\b(INSERT|UPDATE|DELETE|MERGE|INTO|EXEC|EXECUTE|DROP|ALTER|CREATE|TRUNCATE|GRANT"
    r"|REVOKE|DENY|BACKUP|RESTORE|DBCC|SHUTDOWN|WAITFOR|BULK|OPENROWSET|OPENQUERY|OPENDATASOURCE"
    r"|OPENXML|XP_\w*|SP_\w*)\b",
    re.IGNORECASE,
)


class DataSourceUnavailableError(Exception):
    """No usable SQL Server connection is configured (missing DSN, invalid DSN or driver)."""


class QueryExecutionError(Exception):
    """A query failed. The message is generic; details are only logged by type.

    `sqlstate` (e.g. `42S22` invalid column, `HYT00` timeout) is a standard error class without
    any database text; the Text-to-SQL agent uses it to correct a query.
    """

    def __init__(self, message: str, sqlstate: str | None = None) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


@dataclass(frozen=True)
class QueryResult:
    rows: Sequence[Mapping[str, Any]]
    truncated: bool
    columns: tuple[str, ...] = ()
    # Positional values in `columns` order (complete even with duplicate column names).
    records: Sequence[tuple[Any, ...]] = ()


class SqlExecutor(Protocol):
    """What services depend on; lets tests substitute an in-memory executor."""

    async def fetch_all(
        self,
        statement: TextClause,
        params: Mapping[str, Any] | None = None,
        *,
        max_rows: int | None = None,
    ) -> QueryResult: ...


class ImpersonatingSqlExecutor(Protocol):
    """Executor for generated SQL: can run a statement as a less privileged database user."""

    async def fetch_all(
        self,
        statement: TextClause,
        params: Mapping[str, Any] | None = None,
        *,
        max_rows: int | None = None,
        execute_as: str | None = None,
    ) -> QueryResult: ...


def check_read_only(sql: str) -> None:
    """Reject anything but a single comment-free SELECT/WITH without write/exec keywords."""
    if not _READ_ONLY_START.match(sql) or _FORBIDDEN.search(sql):
        raise ValueError("Only single read-only SELECT/WITH statements may be executed")


class ReadOnlySqlExecutor:
    def __init__(self, settings: DatabaseSettings) -> None:
        self._settings = settings
        self._engine: Engine | None = None
        self._engine_lock = threading.Lock()
        # Caps concurrent queries so one page cannot saturate a small database (Azure SQL Basic).
        self._slots = threading.BoundedSemaphore(settings.max_concurrent_queries)
        self._cache: OrderedDict[tuple[Any, ...], tuple[float, QueryResult]] = OrderedDict()
        self._cache_lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return self._settings.mssql_dsn is not None

    def _get_engine(self) -> Engine:
        # Queries run concurrently in worker threads; create exactly one engine (and pool).
        with self._engine_lock:
            if self._engine is None:
                self._engine = self._create_engine()
            return self._engine

    def _create_engine(self) -> Engine:
        dsn = self._settings.mssql_dsn
        if dsn is None:
            raise DataSourceUnavailableError("SQL Server is not configured")
        # Created lazily so the API still starts where no database is configured, e.g. images
        # without the ODBC driver.
        try:
            engine = create_engine(dsn.get_secret_value(), pool_pre_ping=True)
        except (SQLAlchemyError, ImportError) as exc:
            logger.error(
                "SQL Server engine could not be created", extra={"error_type": type(exc).__name__}
            )
            raise DataSourceUnavailableError("SQL Server is not usable") from exc
        timeout = self._settings.query_timeout_seconds

        @event.listens_for(engine, "connect")
        def _set_query_timeout(dbapi_connection: Any, _record: Any) -> None:
            # pyodbc: per-statement timeout in seconds for every cursor of this connection.
            if hasattr(dbapi_connection, "timeout"):
                dbapi_connection.timeout = timeout

        return engine

    async def fetch_all(
        self,
        statement: TextClause,
        params: Mapping[str, Any] | None = None,
        *,
        max_rows: int | None = None,
        execute_as: str | None = None,
    ) -> QueryResult:
        """Runs a read-only statement; `execute_as` impersonates a (less privileged) database
        user for this statement only (`EXECUTE AS USER` ... `REVERT`)."""
        check_read_only(statement.text)
        if execute_as is not None and not _DATABASE_USER.match(execute_as):
            raise ValueError("invalid database user name")
        limit = min(max_rows or self._settings.max_result_rows, self._settings.max_result_rows)
        return await run_in_threadpool(
            self._fetch_all_sync, statement, dict(params or {}), limit, execute_as
        )

    def _fetch_all_sync(
        self,
        statement: TextClause,
        params: dict[str, Any],
        limit: int,
        execute_as: str | None = None,
    ) -> QueryResult:
        # Results depend only on SQL text and parameters, so cached entries are shared across
        # users. Callers authorize *before* executing; caching never bypasses those checks.
        cache_key = (statement.text, tuple(sorted(params.items())), limit, execute_as)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        with self._slots:
            result = self._run(statement, params, limit, execute_as)
        self._cache_put(cache_key, result)
        return result

    def _run(
        self,
        statement: TextClause,
        params: dict[str, Any],
        limit: int,
        execute_as: str | None = None,
    ) -> QueryResult:
        engine = self._get_engine()
        started = time.perf_counter()
        try:
            with engine.connect() as connection:
                try:
                    if execute_as is not None:
                        # Name validated against _DATABASE_USER; EXECUTE AS takes no parameters.
                        connection.exec_driver_sql(f"EXECUTE AS USER = N'{execute_as}'")
                    try:
                        result = connection.execute(statement, params)
                        columns = tuple(result.keys())
                        fetched = result.fetchmany(limit + 1)
                        # Positional values keep every column, also when two share a name.
                        records = [tuple(row) for row in fetched]
                        rows = [dict(row._mapping) for row in fetched]
                    finally:
                        if execute_as is not None:
                            try:
                                connection.exec_driver_sql("REVERT")
                            except SQLAlchemyError:
                                # Never return a still-impersonated connection to the pool.
                                connection.invalidate()
                                raise
                finally:
                    if not connection.invalidated:
                        connection.rollback()
        except SQLAlchemyError as exc:
            sqlstate = _sqlstate(exc)
            logger.error(
                "SQL query failed",
                extra={
                    "error_type": type(exc).__name__,
                    "sqlstate": sqlstate,
                    "duration_ms": _elapsed_ms(started),
                },
            )
            raise QueryExecutionError("Query failed", sqlstate) from exc
        truncated = len(rows) > limit
        logger.debug(
            "SQL query executed",
            extra={
                "row_count": min(len(rows), limit),
                "truncated": truncated,
                "duration_ms": _elapsed_ms(started),
            },
        )
        return QueryResult(
            rows=rows[:limit], truncated=truncated, columns=columns, records=records[:limit]
        )

    def _cache_get(self, key: tuple[Any, ...]) -> QueryResult | None:
        if self._settings.result_cache_seconds <= 0:
            return None
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            expires_at, result = entry
            if expires_at < time.monotonic():
                del self._cache[key]
                return None
            self._cache.move_to_end(key)
            return result

    def _cache_put(self, key: tuple[Any, ...], result: QueryResult) -> None:
        ttl = self._settings.result_cache_seconds
        if ttl <= 0:
            return
        with self._cache_lock:
            self._cache[key] = (time.monotonic() + ttl, result)
            self._cache.move_to_end(key)
            while len(self._cache) > _CACHE_MAX_ENTRIES:
                self._cache.popitem(last=False)

    def dispose(self) -> None:
        with self._cache_lock:
            self._cache.clear()
        with self._engine_lock:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None


def _sqlstate(exc: SQLAlchemyError) -> str | None:
    args = getattr(getattr(exc, "orig", None), "args", ())
    code = args[0] if args else None
    return code if isinstance(code, str) and _SQLSTATE.match(code) else None


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
