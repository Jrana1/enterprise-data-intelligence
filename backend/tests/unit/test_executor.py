import threading
import time

import pytest
import sqlalchemy
from pydantic import SecretStr
from sqlalchemy import text

from app.config import DatabaseSettings
from app.database.executor import (
    DataSourceUnavailableError,
    QueryExecutionError,
    ReadOnlySqlExecutor,
    check_read_only,
)


def _sqlite_executor(max_rows: int = 5000) -> ReadOnlySqlExecutor:
    return ReadOnlySqlExecutor(
        DatabaseSettings(mssql_dsn=SecretStr("sqlite://"), max_result_rows=max_rows)
    )


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM t",
        "UPDATE t SET a = 1",
        "EXEC sp_who",
        "DROP TABLE t",
        "  -- comment\nSELECT 1",
        "/* x */ SELECT 1",
        "WITH c AS (SELECT 1 AS a) DELETE FROM Sales.SalesOrderHeader",
        "SELECT * INTO dbo.copy FROM Sales.SalesOrderHeader",
        "SELECT 1; EXEC xp_cmdshell 'whoami'",
        "SELECT 1; DROP TABLE t",
        "SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'SELECT 1')",
        "SELECT 1 -- trailing comment hides a payload",
        "select * from t where a = 1 /* x */",
        "WITH x AS (SELECT 1 AS a) MERGE INTO t USING x ON 1 = 1 WHEN MATCHED THEN DELETE",
    ],
)
async def test_rejects_anything_but_single_read_only_statements(sql):
    with pytest.raises(ValueError, match="Only single read-only SELECT/WITH"):
        await _sqlite_executor().fetch_all(text(sql))


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a FROM t",
        "WITH c AS (SELECT 1 AS a) SELECT a FROM c",
        "SELECT ModifiedDate, CreditCardApprovalCode FROM Sales.SalesOrderHeader",
    ],
)
def test_accepts_read_only_statements_with_keyword_like_identifiers(sql):
    check_read_only(sql)


async def test_unconfigured_data_source_raises_specific_error():
    with pytest.raises(DataSourceUnavailableError):
        await ReadOnlySqlExecutor(DatabaseSettings()).fetch_all(text("SELECT 1"))


async def test_invalid_dsn_is_reported_as_unavailable_without_leaking_it():
    executor = ReadOnlySqlExecutor(
        DatabaseSettings(mssql_dsn=SecretStr("nosuchdriver://user:hunter2@host/db"))
    )
    with pytest.raises(DataSourceUnavailableError) as excinfo:
        await executor.fetch_all(text("SELECT 1"))
    assert "hunter2" not in str(excinfo.value)


def test_concurrent_first_use_creates_a_single_engine(monkeypatch):
    created = []

    def slow_create_engine(*args, **kwargs):
        time.sleep(0.05)
        engine = sqlalchemy.create_engine(*args, **kwargs)
        created.append(engine)
        return engine

    monkeypatch.setattr("app.database.executor.create_engine", slow_create_engine)
    executor = _sqlite_executor()
    threads = [threading.Thread(target=executor._get_engine) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(created) == 1
    executor.dispose()


async def test_returns_rows_as_mappings_with_bound_parameters():
    result = await _sqlite_executor().fetch_all(text("SELECT :value AS answer"), {"value": 42})
    assert result.rows == [{"answer": 42}]
    assert result.truncated is False


async def test_row_cap_truncates_and_never_exceeds_configured_maximum():
    executor = _sqlite_executor(max_rows=3)
    query = text(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 10) "
        "SELECT i FROM n"
    )
    capped = await executor.fetch_all(query, max_rows=100)
    assert [row["i"] for row in capped.rows] == [1, 2, 3]
    assert capped.truncated is True


async def test_driver_errors_are_mapped_to_generic_error_without_details():
    with pytest.raises(QueryExecutionError) as excinfo:
        await _sqlite_executor().fetch_all(text("SELECT a FROM secret_table_name"))
    assert str(excinfo.value) == "Query failed"
