"""SQLGlot validation of model-generated T-SQL (the only way generated SQL reaches the database).

A statement passes only if all hold:

- it parses as T-SQL, is exactly one statement, and is a SELECT (CTEs and UNION/INTERSECT/EXCEPT
  of SELECTs allowed);
- it contains no write/DDL/EXEC/INTO, variables (``@x``, ``@@VERSION``), table hints, table
  functions (``OPENROWSET`` ...), cross-database or linked-server names, or functions outside the
  allowlist (system/metadata functions are not allowed);
- every table is a schema-qualified table of the caller's visible catalog, and every column
  resolves (via SQLGlot's qualifier) to a column of that catalog; ``SELECT *`` is rejected;
- a ``TOP`` limit is enforced (added, or lowered to ``max_rows``).

The SQL that is executed is re-generated from the validated syntax tree (without comments), so
what was checked is exactly what runs. Failures carry a rule ID and a short detail that is safe to
show to the model for correction: it never contains data.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

MAX_SQL_CHARS = 10_000

ALLOWED_FUNCTIONS = frozenset(
    [
        "ABS",
        "AVG",
        "CAST",
        "CEILING",
        "CHARINDEX",
        "CHOOSE",
        "COALESCE",
        "CONCAT",
        "CONCAT_WS",
        "CONVERT",
        "COUNT",
        "COUNT_BIG",
        "CUME_DIST",
        "CURRENT_TIMESTAMP",
        "DATEADD",
        "DATEDIFF",
        "DATEDIFF_BIG",
        "DATEFROMPARTS",
        "DATENAME",
        "DATEPART",
        "DATETRUNC",
        "DAY",
        "DENSE_RANK",
        "EOMONTH",
        "EXISTS",
        "EXP",
        "FIRST_VALUE",
        "FLOOR",
        "FORMAT",
        "GETDATE",
        "GREATEST",
        "IIF",
        "ISDATE",
        "ISNULL",
        "ISNUMERIC",
        "LAG",
        "LAST_VALUE",
        "LEAD",
        "LEAST",
        "LEFT",
        "LEN",
        "LOG",
        "LOG10",
        "LOWER",
        "LTRIM",
        "MAX",
        "MIN",
        "MONTH",
        "NTILE",
        "NULLIF",
        "PERCENT_RANK",
        "PERCENTILE_CONT",
        "PERCENTILE_DISC",
        "POWER",
        "RANK",
        "REPLACE",
        "REVERSE",
        "RIGHT",
        "ROUND",
        "ROW_NUMBER",
        "RTRIM",
        "SIGN",
        "SQRT",
        "SQUARE",
        "STDEV",
        "STDEVP",
        "STR",
        "STRING_AGG",
        "SUBSTRING",
        "SUM",
        "SYSDATETIME",
        "TRIM",
        "TRY_CAST",
        "TRY_CONVERT",
        "UPPER",
        "VAR",
        "VARP",
        "YEAR",
    ]
)
# Expressions that are never allowed anywhere in the tree.
_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Into,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Use,
    exp.Set,
    exp.Execute,
    exp.Parameter,
    exp.Placeholder,
    exp.WithTableHint,
    exp.Lock,
)
_FUNCTION_NAME = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")


class Rule(StrEnum):
    TOO_LONG = "too_long"
    PARSE_ERROR = "parse_error"
    MULTIPLE_STATEMENTS = "multiple_statements"
    NOT_SELECT = "not_select"
    FORBIDDEN_CONSTRUCT = "forbidden_construct"
    FUNCTION_NOT_ALLOWED = "function_not_allowed"
    SELECT_STAR = "select_star"
    TABLE_NOT_QUALIFIED = "table_not_qualified"
    TABLE_NOT_ALLOWED = "table_not_allowed"
    COLUMN_NOT_ALLOWED = "column_not_allowed"
    TOP_NOT_SUPPORTED = "top_not_supported"


class SqlValidationError(ValueError):
    """Rejected SQL. ``rule`` and ``detail`` are safe to return to the SQL model."""

    def __init__(self, rule: Rule, detail: str) -> None:
        super().__init__(f"{rule.value}: {detail}")
        self.rule = rule
        self.detail = detail


@dataclass(frozen=True)
class ValidatedSql:
    sql: str
    tables: tuple[str, ...]
    row_limit: int


def validate_sql(
    sql: str, allowlist: Mapping[str, frozenset[str]], *, max_rows: int
) -> ValidatedSql:
    """Validates ``sql`` against ``allowlist`` (lower-case ``schema.table`` -> columns).

    Returns the SQL to execute. Raises :class:`SqlValidationError` otherwise.
    """
    if len(sql) > MAX_SQL_CHARS:
        raise SqlValidationError(Rule.TOO_LONG, f"SQL longer than {MAX_SQL_CHARS} characters")
    try:
        statements = [s for s in sqlglot.parse(sql, read="tsql") if s is not None]
    except (ParseError, SqlglotError) as exc:
        raise SqlValidationError(Rule.PARSE_ERROR, _first_line(exc)) from exc
    if len(statements) != 1:
        raise SqlValidationError(Rule.MULTIPLE_STATEMENTS, "exactly one statement is required")
    tree = statements[0]
    if not isinstance(tree, exp.Select | exp.SetOperation):
        raise SqlValidationError(Rule.NOT_SELECT, "only SELECT queries are allowed")

    _check_nodes(tree)
    tables = _check_tables(tree, allowlist)
    _check_columns(tree, allowlist)
    limited = _enforce_top(tree, max_rows)
    return ValidatedSql(
        sql=limited.sql(dialect="tsql", comments=False),
        tables=tuple(sorted(tables)),
        row_limit=max_rows,
    )


def _check_nodes(tree: exp.Expression) -> None:
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise SqlValidationError(
                Rule.FORBIDDEN_CONSTRUCT, f"{type(node).__name__.upper()} is not allowed"
            )
        if isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count):
            raise SqlValidationError(Rule.SELECT_STAR, "list the needed columns instead of *")
        if isinstance(node, exp.Func):
            name = function_name(node)
            if name is not None and name not in ALLOWED_FUNCTIONS:
                raise SqlValidationError(
                    Rule.FUNCTION_NOT_ALLOWED, f"function {name} is not allowed"
                )


def function_name(node: exp.Func) -> str | None:
    """The T-SQL function name as it will be executed (None for keyword syntax like CASE)."""
    if isinstance(node, exp.Anonymous):
        return node.name.upper()
    rendered = node.sql(dialect="tsql", comments=False)
    match = _FUNCTION_NAME.match(rendered)
    if match:
        return match.group(1).upper()
    keyword = rendered.strip().upper()
    # Niladic functions such as CURRENT_TIMESTAMP; other renderings (CASE ..., a + b) are syntax.
    return keyword if keyword.isidentifier() else None


def _cte_names(tree: exp.Expression) -> set[str]:
    return {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}


def _check_tables(tree: exp.Expression, allowlist: Mapping[str, frozenset[str]]) -> set[str]:
    ctes = _cte_names(tree)
    used: set[str] = set()
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise SqlValidationError(Rule.FORBIDDEN_CONSTRUCT, "table functions are not allowed")
        if table.catalog:
            raise SqlValidationError(
                Rule.FORBIDDEN_CONSTRUCT, "database or server names are not allowed"
            )
        name = table.name.lower()
        if not table.db:
            if name in ctes:
                continue
            raise SqlValidationError(
                Rule.TABLE_NOT_QUALIFIED,
                f"use schema-qualified table names, e.g. Sales.{table.name}",
            )
        qualified = f"{table.db.lower()}.{name}"
        if qualified not in allowlist:
            raise SqlValidationError(
                Rule.TABLE_NOT_ALLOWED, f"table {table.db}.{table.name} is not available"
            )
        used.add(qualified)
    if not used:
        raise SqlValidationError(Rule.TABLE_NOT_ALLOWED, "the query must read a catalog table")
    return used


def _check_columns(tree: exp.Expression, allowlist: Mapping[str, frozenset[str]]) -> None:
    nested: dict[str, dict[str, dict[str, str]]] = {}
    for qualified, columns in allowlist.items():
        db, table = qualified.split(".", 1)
        nested.setdefault(db, {})[table] = dict.fromkeys(columns, "UNKNOWN")
    schema: dict[str, object] = dict(nested)
    try:
        qualified_tree = qualify(
            tree.copy(), schema=schema, dialect="tsql", validate_qualify_columns=True
        )
    except OptimizeError as exc:
        raise SqlValidationError(Rule.COLUMN_NOT_ALLOWED, _first_line(exc)) from exc
    # Belt and braces: every column read from a base table must be in that table's allowlist.
    for scope in traverse_scope(qualified_tree):
        for column in scope.columns:
            source = scope.sources.get(column.table)
            if isinstance(source, exp.Table):
                table = f"{source.db.lower()}.{source.name.lower()}"
                if column.name.lower() not in allowlist.get(table, frozenset()):
                    raise SqlValidationError(
                        Rule.COLUMN_NOT_ALLOWED,
                        f"column {column.name} of {source.db}.{source.name} is not available",
                    )


def _enforce_top(tree: exp.Expression, max_rows: int) -> exp.Expression:
    tree = tree.copy()
    if isinstance(tree, exp.SetOperation):
        # Generated wrapper (trusted): the union's own ORDER BY/TOP stay inside.
        return exp.select("*").from_(tree.subquery("limited_result")).limit(max_rows)
    if not isinstance(tree, exp.Select):
        raise SqlValidationError(Rule.NOT_SELECT, "only SELECT queries are allowed")
    if tree.args.get("offset") is not None:
        raise SqlValidationError(
            Rule.TOP_NOT_SUPPORTED, "OFFSET/FETCH is not supported; use TOP (n) with ORDER BY"
        )
    limit = tree.args.get("limit")
    if limit is None:
        return tree.limit(max_rows)
    options = limit.args.get("limit_options")
    value = limit.expression
    if (
        options is not None and (options.args.get("percent") or options.args.get("with_ties"))
    ) or not (isinstance(value, exp.Literal) and value.is_int):
        raise SqlValidationError(
            Rule.TOP_NOT_SUPPORTED, "use TOP (n) with a number (no PERCENT, WITH TIES or variables)"
        )
    if int(value.name) > max_rows:
        return tree.limit(max_rows)
    return tree


def _first_line(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0][:300] if str(exc).strip() else type(exc).__name__
