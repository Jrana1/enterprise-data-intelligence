import pytest

from app.security.permissions import Department, Principal
from app.text_to_sql.catalog import default_catalogs
from app.text_to_sql.validator import (
    MAX_SQL_CHARS,
    Rule,
    SqlValidationError,
    validate_sql,
)

ROLES = {
    Department.SALES: "sales_analyst",
    Department.HR: "hr_manager",
    Department.PURCHASING: "purchasing_analyst",
}


def allowlist(department: Department, role: str | None = None) -> dict[str, frozenset[str]]:
    principal = Principal(subject="t", roles=frozenset({role or ROLES[department]}))
    return default_catalogs()[department].visible_to(principal).column_allowlist()


SALES = allowlist(Department.SALES)
HR_ANALYST = allowlist(Department.HR, "hr_analyst")
HR_MANAGER = allowlist(Department.HR, "hr_manager")


def reject(sql: str, rule: Rule, allow: dict[str, frozenset[str]] = SALES) -> None:
    with pytest.raises(SqlValidationError) as info:
        validate_sql(sql, allow, max_rows=100)
    assert info.value.rule is rule, info.value


@pytest.mark.parametrize("department", list(Department), ids=[d.value for d in Department])
def test_all_catalog_examples_are_valid(department: Department) -> None:
    allow = allowlist(department)
    for example in default_catalogs()[department].examples:
        validated = validate_sql(example.sql, allow, max_rows=500)
        assert validated.sql.upper().startswith(("SELECT TOP", "WITH"))


@pytest.mark.parametrize(
    ("sql", "rule"),
    [
        ("DELETE FROM Sales.Store", Rule.NOT_SELECT),
        ("UPDATE Sales.Store SET Name = 'x'", Rule.NOT_SELECT),
        ("INSERT INTO Sales.Store (Name) VALUES ('x')", Rule.NOT_SELECT),
        ("DROP TABLE Sales.Store", Rule.NOT_SELECT),
        ("EXEC sp_who", Rule.NOT_SELECT),
        ("exec('SELECT 1')", Rule.NOT_SELECT),
        ("SELECT 1; DROP TABLE Sales.Store", Rule.MULTIPLE_STATEMENTS),
        ("SELECT s.Name FROM Sales.Store AS s; SELECT 1", Rule.MULTIPLE_STATEMENTS),
        (
            "SELECT s.Name FROM Sales.Store AS s /* ; */; DELETE FROM Sales.Store",
            Rule.MULTIPLE_STATEMENTS,
        ),
        ("WAITFOR DELAY '00:00:10'", Rule.PARSE_ERROR),
        ("SELECT s.Name INTO #copy FROM Sales.Store AS s", Rule.FORBIDDEN_CONSTRUCT),
        ("SELECT s.Name INTO dbo.Copy FROM Sales.Store AS s", Rule.FORBIDDEN_CONSTRUCT),
        ("SELECT @@VERSION AS v FROM Sales.Store AS s", Rule.FORBIDDEN_CONSTRUCT),
        ("SELECT s.Name FROM Sales.Store AS s WHERE s.Name = @name", Rule.FORBIDDEN_CONSTRUCT),
        ("SELECT s.Name FROM Sales.Store AS s WITH (TABLOCKX)", Rule.FORBIDDEN_CONSTRUCT),
        (
            "SELECT x.a FROM OPENROWSET('SQLNCLI', 'Server=x;', 'SELECT 1') AS x",
            Rule.FUNCTION_NOT_ALLOWED,
        ),
        ("SELECT x.a FROM OPENQUERY(srv, 'SELECT 1') AS x", Rule.FUNCTION_NOT_ALLOWED),
        ("SELECT s.Name FROM otherdb.Sales.Store AS s", Rule.FORBIDDEN_CONSTRUCT),
        ("SELECT s.Name FROM srv.AdventureWorks2022.Sales.Store AS s", Rule.FORBIDDEN_CONSTRUCT),
        ("SELECT DB_NAME() AS d FROM Sales.Store AS s", Rule.FUNCTION_NOT_ALLOWED),
        ("SELECT SUSER_SNAME() AS u FROM Sales.Store AS s", Rule.FUNCTION_NOT_ALLOWED),
        ("SELECT OBJECT_ID('Sales.Store') AS o FROM Sales.Store AS s", Rule.FUNCTION_NOT_ALLOWED),
        ("SELECT HOST_NAME() AS h FROM Sales.Store AS s", Rule.FUNCTION_NOT_ALLOWED),
        ("SELECT * FROM Sales.Store", Rule.SELECT_STAR),
        ("SELECT s.* FROM Sales.Store AS s", Rule.SELECT_STAR),
        ("SELECT q.Name FROM (SELECT * FROM Sales.Store) AS q", Rule.SELECT_STAR),
        ("SELECT Name FROM Store", Rule.TABLE_NOT_QUALIFIED),
        ("SELECT c.CardNumber FROM Sales.CreditCard AS c", Rule.TABLE_NOT_ALLOWED),
        ("SELECT p.FirstName FROM Person.Person AS p", Rule.TABLE_NOT_ALLOWED),
        ("SELECT t.name FROM sys.tables AS t", Rule.TABLE_NOT_ALLOWED),
        ("SELECT c.COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS AS c", Rule.TABLE_NOT_ALLOWED),
        ("SELECT d.Name FROM HumanResources.Department AS d", Rule.TABLE_NOT_ALLOWED),
        (
            "SELECT s.Name FROM Sales.Store AS s "
            "UNION SELECT c.CardType FROM Sales.CreditCard AS c",
            Rule.TABLE_NOT_ALLOWED,
        ),
        (
            "WITH x AS (SELECT c.CardNumber FROM Sales.CreditCard AS c) SELECT x.CardNumber FROM x",
            Rule.TABLE_NOT_ALLOWED,
        ),
        (
            "SELECT s.Name FROM Sales.Store AS s WHERE EXISTS "
            "(SELECT 1 FROM Sales.PersonCreditCard AS p)",
            Rule.TABLE_NOT_ALLOWED,
        ),
        ("SELECT h.CreditCardID FROM Sales.SalesOrderHeader AS h", Rule.COLUMN_NOT_ALLOWED),
        ("SELECT sp.Bonus FROM Sales.SalesPerson AS sp", Rule.COLUMN_NOT_ALLOWED),
        (
            "SELECT TerritoryID FROM Sales.SalesOrderHeader h JOIN Sales.SalesTerritory t "
            "ON t.TerritoryID = h.TerritoryID",
            Rule.COLUMN_NOT_ALLOWED,
        ),  # ambiguous
        ("SELECT TOP (5) PERCENT s.Name FROM Sales.Store AS s", Rule.TOP_NOT_SUPPORTED),
        (
            "SELECT TOP (5) WITH TIES s.Name FROM Sales.Store AS s ORDER BY s.Name",
            Rule.TOP_NOT_SUPPORTED,
        ),
        (
            "SELECT s.Name FROM Sales.Store AS s ORDER BY s.Name "
            "OFFSET 5 ROWS FETCH NEXT 5 ROWS ONLY",
            Rule.TOP_NOT_SUPPORTED,
        ),
        ("SELECT 1 AS one", Rule.TABLE_NOT_ALLOWED),
        ("SELEC s.Name FROM Sales.Store AS s", Rule.PARSE_ERROR),
    ],
)
def test_forbidden_sql_is_rejected(sql: str, rule: Rule) -> None:
    reject(sql, rule)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT e.JobTitle FROM HumanResources.Employee AS e WHERE e.Gender = 'F'",
        "SELECT [Gender] FROM [HumanResources].[Employee]",
        "SELECT e.JobTitle FROM HumanResources.Employee AS e ORDER BY e.BirthDate",
        "SELECT COUNT(*) AS n FROM HumanResources.Employee AS e GROUP BY e.MaritalStatus",
        "SELECT v.FirstName FROM HumanResources.vEmployeeDepartment AS v",
        "SELECT e.NationalIDNumber FROM HumanResources.Employee AS e",
    ],
)
def test_sensitive_hr_columns_require_permission(sql: str) -> None:
    reject(sql, Rule.COLUMN_NOT_ALLOWED, HR_ANALYST)


def test_pay_history_is_hidden_without_sensitive_permission() -> None:
    sql = "SELECT AVG(p.Rate) AS r FROM HumanResources.EmployeePayHistory AS p"

    reject(sql, Rule.TABLE_NOT_ALLOWED, HR_ANALYST)
    assert validate_sql(sql, HR_MANAGER, max_rows=10).tables == (
        "humanresources.employeepayhistory",
    )


def test_national_id_is_never_available() -> None:
    reject(
        "SELECT e.NationalIDNumber FROM HumanResources.Employee AS e",
        Rule.COLUMN_NOT_ALLOWED,
        HR_MANAGER,
    )


@pytest.mark.parametrize(
    ("sql", "expected_top"),
    [
        ("SELECT s.Name FROM Sales.Store AS s", "TOP 100"),
        ("SELECT TOP (5) s.Name FROM Sales.Store AS s", "TOP 5"),
        ("SELECT TOP 100000 s.Name FROM Sales.Store AS s", "TOP 100"),
    ],
)
def test_top_is_enforced(sql: str, expected_top: str) -> None:
    assert expected_top in validate_sql(sql, SALES, max_rows=100).sql


def test_union_is_wrapped_with_top() -> None:
    sql = "SELECT s.Name FROM Sales.Store AS s UNION SELECT t.Name FROM Sales.SalesTerritory AS t"

    validated = validate_sql(sql, SALES, max_rows=50)

    assert validated.sql.startswith("SELECT TOP 50 * FROM (SELECT")
    assert validated.tables == ("sales.salesterritory", "sales.store")


def test_comments_are_removed_and_identifiers_kept() -> None:
    sql = "-- top stores\nSELECT s.Name /* store */ FROM Sales.Store AS s"

    validated = validate_sql(sql, SALES, max_rows=10)

    assert validated.sql == "SELECT TOP 10 s.Name FROM Sales.Store AS s"


def test_case_insensitive_and_bracketed_identifiers_are_accepted() -> None:
    sql = "SELECT t.[Group], COUNT(*) AS n FROM sales.SALESTERRITORY AS t GROUP BY t.[Group]"

    assert validate_sql(sql, SALES, max_rows=10).tables == ("sales.salesterritory",)


def test_window_functions_and_ctes_are_accepted() -> None:
    sql = (
        "WITH r AS (SELECT h.TerritoryID, SUM(h.SubTotal) AS revenue, "
        "RANK() OVER (ORDER BY SUM(h.SubTotal) DESC) AS rk "
        "FROM Sales.SalesOrderHeader AS h GROUP BY h.TerritoryID) "
        "SELECT r.TerritoryID, r.revenue FROM r WHERE r.rk <= 3"
    )

    assert validate_sql(sql, SALES, max_rows=10).tables == ("sales.salesorderheader",)


def test_overlong_sql_is_rejected() -> None:
    reject(
        "SELECT s.Name FROM Sales.Store AS s WHERE " + "1 = 1 AND " * MAX_SQL_CHARS,  # noqa: S608
        Rule.TOO_LONG,
    )
