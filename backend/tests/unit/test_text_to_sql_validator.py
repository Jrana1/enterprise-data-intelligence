import pytest

from app.security.permissions import Department, Principal
from app.text_to_sql.catalog import default_catalogs
from app.text_to_sql.validator import (
    MAX_SQL_CHARS,
    Rule,
    SqlPolicy,
    SqlValidationError,
    validate_sql,
)

ROLES = {
    Department.SALES: "sales_analyst",
    Department.HR: "hr_manager",
    Department.PURCHASING: "purchasing_analyst",
}


def allowlist(department: Department, role: str | None = None) -> SqlPolicy:
    principal = Principal(subject="t", roles=frozenset({role or ROLES[department]}))
    return default_catalogs()[department].visible_to(principal).sql_policy()


SALES = allowlist(Department.SALES)
HR_ANALYST = allowlist(Department.HR, "hr_analyst")
HR_MANAGER = allowlist(Department.HR, "hr_manager")


def reject(sql: str, rule: Rule, allow: SqlPolicy = SALES) -> None:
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
            Rule.COLUMN_NOT_QUALIFIED,
        ),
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
        "SELECT e.[Gender] AS g FROM [HumanResources].[Employee] AS e",
        "SELECT e.JobTitle FROM HumanResources.Employee AS e ORDER BY e.BirthDate",
        "SELECT COUNT(*) AS n FROM HumanResources.Employee AS e GROUP BY e.MaritalStatus",
        "SELECT v.FirstName FROM HumanResources.vEmployeeDepartment AS v",
        "SELECT e.NationalIDNumber FROM HumanResources.Employee AS e",
    ],
)
def test_sensitive_hr_columns_require_permission(sql: str) -> None:
    reject(sql, Rule.COLUMN_NOT_ALLOWED, HR_ANALYST)


def test_pay_history_is_hidden_without_sensitive_permission() -> None:
    sql = "SELECT AVG(p.Rate) AS r FROM HumanResources.EmployeePayHistory AS p HAVING COUNT(*) >= 5"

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


# --- regressions from the security review ---------------------------------------------------

HR_ANALYST_EXPLOITS = [
    # Unqualified hidden column in a subquery next to a decoy derived table of the same name.
    "SELECT e0.BusinessEntityID AS id, (SELECT TOP 1 NationalIDNumber "
    "FROM HumanResources.Employee AS e WHERE e.BusinessEntityID = e0.BusinessEntityID) AS nat "
    "FROM HumanResources.Employee AS e0 JOIN (SELECT '' AS NationalIDNumber, 1 AS k) AS z "
    "ON z.k = 1",
    # The same with a qualified inner column.
    "SELECT e0.BusinessEntityID AS id, (SELECT TOP 1 e.BirthDate FROM HumanResources.Employee "
    "AS e WHERE e.BusinessEntityID = e0.BusinessEntityID) AS bd FROM HumanResources.Employee "
    "AS e0 JOIN (SELECT 1 AS BirthDate, 1 AS k) AS z ON z.k = 1",
    "SELECT v.BusinessEntityID AS id, (SELECT TOP 1 v2.FirstName FROM "
    "HumanResources.vEmployeeDepartment AS v2 WHERE v2.BusinessEntityID = v.BusinessEntityID) "
    "AS n FROM HumanResources.vEmployeeDepartment AS v JOIN (SELECT '' AS FirstName, 1 AS k) "
    "AS z ON z.k = 1",
]


@pytest.mark.parametrize("sql", HR_ANALYST_EXPLOITS)
def test_hidden_columns_resolve_like_sql_server(sql: str) -> None:
    with pytest.raises(SqlValidationError) as info:
        validate_sql(sql, HR_ANALYST, max_rows=10)
    assert info.value.rule in {Rule.COLUMN_NOT_ALLOWED, Rule.COLUMN_NOT_QUALIFIED}


@pytest.mark.parametrize(
    ("sql", "rule"),
    [
        (
            "SELECT h.SalesOrderID AS id, (SELECT TOP 1 h2.CreditCardID FROM "
            "Sales.SalesOrderHeader AS h2 WHERE h2.SalesOrderID = h.SalesOrderID) AS cc "
            "FROM Sales.SalesOrderHeader AS h JOIN (SELECT 0 AS CreditCardID, 1 AS k) AS z "
            "ON z.k = 1",
            Rule.COLUMN_NOT_ALLOWED,
        ),
        (
            "SELECT s.Name AS n FROM Sales.Store AS s CROSS JOIN Sales.Store AS s2",
            Rule.JOIN_NOT_ALLOWED,
        ),
        ("SELECT s.Name AS n FROM Sales.Store AS s, Sales.Store AS s2", Rule.JOIN_NOT_ALLOWED),
        (
            "SELECT s.Name AS n FROM Sales.Store AS s CROSS APPLY "
            "(SELECT TOP 1 t.Name FROM Sales.SalesTerritory AS t) AS x",
            Rule.JOIN_NOT_ALLOWED,
        ),
        ("SELECT s.Name AS n FROM Sales.Store AS s OPTION (MAXDOP 0)", Rule.FORBIDDEN_CONSTRUCT),
        (
            "SELECT TOP 1 (SELECT d.SalesOrderID, d.LineTotal FROM Sales.SalesOrderDetail AS d "
            "FOR JSON PATH) AS j FROM Sales.Currency AS c",
            Rule.FORBIDDEN_CONSTRUCT,
        ),
        (
            "WITH a AS (SELECT COUNT(*) AS n FROM sysobjects), sysobjects AS "
            "(SELECT s.Name AS z FROM Sales.Store AS s) SELECT a.n AS n FROM a",
            Rule.TABLE_NOT_QUALIFIED,
        ),
        (
            "SELECT p.Name, c.Name FROM Production.Product AS p JOIN Production.ProductSubcategory "
            "AS c ON c.ProductSubcategoryID = p.ProductSubcategoryID",
            Rule.OUTPUT_COLUMNS,
        ),
        ("SELECT COUNT(*) FROM Sales.Store AS s", Rule.OUTPUT_COLUMNS),
        ("SELECT Name AS n FROM Sales.Store AS s", Rule.COLUMN_NOT_QUALIFIED),
    ],
)
def test_review_findings_are_rejected(sql: str, rule: Rule) -> None:
    reject(sql, rule)


@pytest.mark.parametrize(
    ("sql", "rule"),
    [
        (
            "SELECT v.FirstName AS f, p.Rate AS r FROM HumanResources.vEmployeeDepartment AS v "
            "JOIN HumanResources.EmployeePayHistory AS p "
            "ON p.BusinessEntityID = v.BusinessEntityID",
            Rule.AGGREGATE_ONLY,
        ),
        (
            "SELECT v.Department AS d, e.Gender AS g, COUNT(*) AS n FROM "
            "HumanResources.vEmployeeDepartment AS v JOIN HumanResources.Employee AS e "
            "ON e.BusinessEntityID = v.BusinessEntityID GROUP BY v.Department, e.Gender "
            "HAVING COUNT(*) >= 5",
            Rule.AGGREGATE_ONLY,
        ),
        (
            "SELECT COUNT(*) AS n FROM HumanResources.Employee AS e WHERE e.Gender = 'F' "
            "HAVING COUNT(*) >= 5",
            Rule.AGGREGATE_ONLY,
        ),
        (
            "SELECT AVG(p.Rate) AS r FROM HumanResources.EmployeePayHistory AS p "
            "WHERE p.BusinessEntityID = 5",
            Rule.MIN_GROUP_SIZE,
        ),
        (
            "SELECT AVG(p.Rate) AS r FROM HumanResources.EmployeePayHistory AS p "
            "HAVING COUNT(*) >= 2",
            Rule.MIN_GROUP_SIZE,
        ),
        (
            "SELECT p.BusinessEntityID AS id, AVG(p.Rate) OVER (PARTITION BY p.BusinessEntityID) "
            "AS r FROM HumanResources.EmployeePayHistory AS p",
            Rule.AGGREGATE_ONLY,
        ),
        (
            "WITH x AS (SELECT p.Rate AS r, p.BusinessEntityID AS id FROM "
            "HumanResources.EmployeePayHistory AS p) SELECT x.id AS id, x.r AS r FROM x",
            Rule.AGGREGATE_ONLY,
        ),
        (
            "SELECT e.BusinessEntityID AS id FROM HumanResources.Employee AS e WHERE "
            "e.BusinessEntityID IN (SELECT p.BusinessEntityID "
            "FROM HumanResources.EmployeePayHistory AS p WHERE p.Rate > 50)",
            Rule.AGGREGATE_ONLY,
        ),
    ],
)
def test_sensitive_hr_data_is_aggregate_only(sql: str, rule: Rule) -> None:
    reject(sql, rule, HR_MANAGER)


@pytest.mark.parametrize(
    "sql",
    [
        "WITH x AS (SELECT p.Rate AS r, p.BusinessEntityID AS id FROM "
        "HumanResources.EmployeePayHistory AS p) SELECT AVG(x.r) AS avg_rate FROM x "
        "HAVING COUNT(*) >= 5",
        "SELECT d.GroupName AS g, "
        "AVG(CASE WHEN e.Gender = 'F' THEN 1.0 ELSE 0 END) AS female_share "
        "FROM HumanResources.EmployeeDepartmentHistory AS h JOIN HumanResources.Employee AS e "
        "ON e.BusinessEntityID = h.BusinessEntityID JOIN HumanResources.Department AS d "
        "ON d.DepartmentID = h.DepartmentID GROUP BY d.GroupName HAVING COUNT(*) > 4",
    ],
)
def test_large_group_aggregates_of_sensitive_data_are_allowed(sql: str) -> None:
    assert validate_sql(sql, HR_MANAGER, max_rows=10).tables
