"""SQLGlot validation of model-generated T-SQL (the only way generated SQL reaches the database).

A statement passes only if all hold:

- it parses as T-SQL, is exactly one statement, and is a SELECT (CTEs and UNION/INTERSECT/EXCEPT
  of SELECTs allowed);
- it contains no write/DDL/EXEC/INTO, variables (``@x``, ``@@VERSION``), table hints, query
  hints (``OPTION``), ``FOR XML/JSON``, table functions (``OPENROWSET`` ...), ``APPLY``, joins
  without a condition, cross-database or linked-server names, or functions outside the allowlist;
- every table is a schema-qualified table of the caller's visible catalog (CTE references are
  resolved per scope); every column is qualified with a table alias and resolves - against
  *all* real columns of the table, as SQL Server resolves it - to a column the caller may read;
  ``SELECT *`` is rejected; output columns have unique, non-empty names;
- columns marked aggregate-only (pay, personal attributes) are used only inside aggregate
  functions (or passed through a CTE/derived table to one), in queries that keep only groups of
  at least ``min_group_size`` rows (``HAVING COUNT(*) >= 5``);
- a ``TOP`` limit is enforced (added, or lowered to ``max_rows``).

The SQL that is executed is re-generated from the validated syntax tree (without comments), so
what was checked is exactly what runs. Failures carry a rule ID and a short detail that is safe to
show to the model for correction: it never contains data.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

MAX_SQL_CHARS = 10_000
MAX_JOINS = 10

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
        "PERCENTILE_CONT",
        "PERCENTILE_DISC",
        "PERCENT_RANK",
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
    exp.QueryOption,
    exp.ForClause,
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
    JOIN_NOT_ALLOWED = "join_not_allowed"
    TABLE_NOT_QUALIFIED = "table_not_qualified"
    TABLE_NOT_ALLOWED = "table_not_allowed"
    COLUMN_NOT_QUALIFIED = "column_not_qualified"
    COLUMN_NOT_ALLOWED = "column_not_allowed"
    OUTPUT_COLUMNS = "output_columns"
    AGGREGATE_ONLY = "aggregate_only"
    MIN_GROUP_SIZE = "min_group_size"
    TOP_NOT_SUPPORTED = "top_not_supported"


class SqlValidationError(ValueError):
    """Rejected SQL. ``rule`` and ``detail`` are safe to return to the SQL model."""

    def __init__(self, rule: Rule, detail: str) -> None:
        super().__init__(f"{rule.value}: {detail}")
        self.rule = rule
        self.detail = detail


@dataclass(frozen=True)
class SqlPolicy:
    """What a caller's SQL may read; all names lower-case.

    ``allowed``: ``schema.table`` -> columns the caller may read. ``known``: ``schema.table`` ->
    every real column of that table (resolution must see hidden columns to reject them).
    ``aggregate_only``: ``schema.table.column`` usable only inside aggregates of large groups.
    """

    allowed: Mapping[str, frozenset[str]]
    known: Mapping[str, frozenset[str]]
    aggregate_only: frozenset[str] = field(default_factory=frozenset)
    min_group_size: int = 5


@dataclass(frozen=True)
class ValidatedSql:
    sql: str
    tables: tuple[str, ...]
    row_limit: int


def validate_sql(sql: str, policy: SqlPolicy, *, max_rows: int) -> ValidatedSql:
    """Returns the SQL to execute, or raises :class:`SqlValidationError`."""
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
    _check_joins(tree)
    tables = _check_tables(tree, policy.allowed)
    _check_qualified_columns(tree)
    _check_output_columns(tree)
    qualified = _check_columns(tree, policy)
    if policy.aggregate_only:
        _check_aggregate_only(qualified, policy)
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


def _check_joins(tree: exp.Expression) -> None:
    joins = list(tree.find_all(exp.Join))
    if len(joins) > MAX_JOINS:
        raise SqlValidationError(Rule.JOIN_NOT_ALLOWED, f"at most {MAX_JOINS} joins")
    for join in joins:
        if isinstance(join.this, exp.Lateral):
            raise SqlValidationError(Rule.JOIN_NOT_ALLOWED, "CROSS/OUTER APPLY is not allowed")
        if join.args.get("on") is None and not join.args.get("using"):
            raise SqlValidationError(
                Rule.JOIN_NOT_ALLOWED,
                "every JOIN needs an ON condition (no CROSS JOIN or comma-separated tables)",
            )


def _check_tables(tree: exp.Expression, allowed: Mapping[str, frozenset[str]]) -> set[str]:
    used: set[str] = set()
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise SqlValidationError(Rule.FORBIDDEN_CONSTRUCT, "table functions are not allowed")
        if table.catalog:
            raise SqlValidationError(
                Rule.FORBIDDEN_CONSTRUCT, "database or server names are not allowed"
            )
        if table.db:
            qualified = f"{table.db.lower()}.{table.name.lower()}"
            if qualified not in allowed:
                raise SqlValidationError(
                    Rule.TABLE_NOT_ALLOWED, f"table {table.db}.{table.name} is not available"
                )
            used.add(qualified)
    # Unqualified names must be CTEs visible in their scope (a forward reference to a later CTE
    # resolves to a database object in SQL Server, e.g. a system view).
    for scope in traverse_scope(tree):
        for source in scope.sources.values():
            if isinstance(source, exp.Table) and not source.db:
                raise SqlValidationError(
                    Rule.TABLE_NOT_QUALIFIED,
                    f"use schema-qualified table names, e.g. Sales.{source.name}",
                )
    if not used:
        raise SqlValidationError(Rule.TABLE_NOT_ALLOWED, "the query must read a catalog table")
    return used


def _output_names(node: exp.Expression) -> list[str]:
    select = node if isinstance(node, exp.Select) else node.find(exp.Select)
    return [e.alias_or_name for e in select.expressions] if select is not None else []


def _check_qualified_columns(tree: exp.Expression) -> None:
    """Every column carries a table alias; only ORDER BY may name an output column."""
    for column in tree.find_all(exp.Column):
        if column.table:
            continue
        order = column.find_ancestor(exp.Order)
        owner = order.parent if order is not None else None
        if isinstance(owner, exp.Select | exp.SetOperation) and column.name.lower() in {
            n.lower() for n in _output_names(owner)
        }:
            continue
        raise SqlValidationError(
            Rule.COLUMN_NOT_QUALIFIED,
            f"qualify column {column.name} with its table alias (e.g. h.{column.name})",
        )


def _check_output_columns(tree: exp.Expression) -> None:
    names = _output_names(tree)
    lowered = [n.lower() for n in names]
    if any(not n or n == "*" for n in names) or len(set(lowered)) != len(lowered):
        raise SqlValidationError(
            Rule.OUTPUT_COLUMNS, "give every output column a unique alias (AS name)"
        )


def _check_columns(tree: exp.Expression, policy: SqlPolicy) -> exp.Expression:
    schema: dict[str, dict[str, dict[str, str]]] = {}
    for table in policy.allowed:
        known = policy.known.get(table)
        if known is None:
            # Without the full column list hidden columns could resolve elsewhere: fail closed.
            raise SqlValidationError(Rule.TABLE_NOT_ALLOWED, f"table {table} is not available")
        db, name = table.split(".", 1)
        schema.setdefault(db, {})[name] = dict.fromkeys(known, "UNKNOWN")
    mapping: dict[str, object] = dict(schema)
    try:
        qualified = qualify(
            tree.copy(), schema=mapping, dialect="tsql", validate_qualify_columns=True
        )
    except OptimizeError as exc:
        raise SqlValidationError(Rule.COLUMN_NOT_ALLOWED, _first_line(exc)) from exc
    for scope in traverse_scope(qualified):
        for column in scope.columns:
            source = scope.sources.get(column.table)
            if isinstance(source, exp.Table):
                table = f"{source.db.lower()}.{source.name.lower()}"
                if column.name.lower() not in policy.allowed.get(table, frozenset()):
                    raise SqlValidationError(
                        Rule.COLUMN_NOT_ALLOWED,
                        f"column {column.name} of {source.db}.{source.name} is not available",
                    )
    return qualified


def _base_columns(column: exp.Column, scope: Scope, depth: int = 0) -> set[str]:
    """``schema.table.column`` names a column ultimately reads (through CTEs/derived tables)."""
    if depth > 20:
        return set()
    source = scope.sources.get(column.table)
    if isinstance(source, exp.Table):
        return {f"{source.db.lower()}.{source.name.lower()}.{column.name.lower()}"}
    if not isinstance(source, Scope):
        return set()
    branches = _select_branches(source)
    position: int | None = None
    found: set[str] = set()
    for branch in branches:
        select = branch.expression
        if not isinstance(select, exp.Select):
            continue
        names = [e.alias_or_name.lower() for e in select.expressions]
        if position is None:
            if column.name.lower() not in names:
                return found
            position = names.index(column.name.lower())
        if position < len(select.expressions):
            for inner in select.expressions[position].find_all(exp.Column):
                found |= _base_columns(inner, branch, depth + 1)
    return found


def _select_branches(scope: Scope) -> list[Scope]:
    """The SELECT scopes of a (possibly nested) UNION/INTERSECT/EXCEPT, or the scope itself."""
    if not scope.set_operation_scopes:
        return [scope]
    return [b for child in scope.set_operation_scopes for b in _select_branches(child)]


def _in_aggregate(column: exp.Column) -> bool:
    node: Any = column.parent
    while node is not None and not isinstance(node, exp.Select):
        if isinstance(node, exp.AggFunc) and not isinstance(node.parent, exp.Window):
            return True
        node = node.parent
    return False


def _is_passthrough(column: exp.Column, scope: Scope) -> bool:
    """A bare column projected by a CTE or derived table (aggregated further out)."""
    if not (scope.is_cte or scope.is_derived_table):
        return False
    parent = column.parent
    projection = parent if isinstance(parent, exp.Alias) else column
    return isinstance(scope.expression, exp.Select) and projection in scope.expression.expressions


def _has_min_group(select: exp.Select, minimum: int) -> bool:
    having = select.args.get("having")
    if having is None:
        return False
    conditions = list(having.this.flatten()) if isinstance(having.this, exp.And) else [having.this]
    for condition in conditions:
        if isinstance(condition, exp.GTE | exp.GT):
            left, right = condition.this, condition.expression
        elif isinstance(condition, exp.LTE | exp.LT):
            left, right = condition.expression, condition.this
        else:
            continue
        if not (isinstance(left, exp.Count) and isinstance(right, exp.Literal) and right.is_int):
            continue
        bound = int(right.name) + (1 if isinstance(condition, exp.GT | exp.LT) else 0)
        if bound >= minimum:
            return True
    return False


def _check_aggregate_only(tree: exp.Expression, policy: SqlPolicy) -> None:
    sensitive_selects: list[exp.Select] = []
    for scope in traverse_scope(tree):
        for column in scope.columns:
            names = _base_columns(column, scope) & policy.aggregate_only
            if not names:
                continue
            label = sorted(names)[0].split(".", 2)[2]
            if _in_aggregate(column):
                select = column.find_ancestor(exp.Select)
                if select is not None:
                    sensitive_selects.append(select)
            elif not _is_passthrough(column, scope):
                raise SqlValidationError(
                    Rule.AGGREGATE_ONLY,
                    f"{label} may only be used inside aggregate functions (AVG, SUM, MIN, MAX, "
                    "COUNT), not as a filter, group or output value",
                )
    for select in sensitive_selects:
        if not _has_min_group(select, policy.min_group_size):
            raise SqlValidationError(
                Rule.MIN_GROUP_SIZE,
                f"aggregates of sensitive data need HAVING COUNT(*) >= {policy.min_group_size} "
                "in the same SELECT",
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
    special = options is not None and (options.args.get("percent") or options.args.get("with_ties"))
    if special or not (isinstance(value, exp.Literal) and value.is_int):
        raise SqlValidationError(
            Rule.TOP_NOT_SUPPORTED, "use TOP (n) with a number (no PERCENT, WITH TIES or variables)"
        )
    if int(value.name) > max_rows:
        return tree.limit(max_rows)
    return tree


def lower_names(names: Iterable[str]) -> frozenset[str]:
    return frozenset(n.lower() for n in names)


def _first_line(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0][:300] if str(exc).strip() else type(exc).__name__
