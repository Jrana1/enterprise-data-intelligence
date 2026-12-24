import pytest

from app.rag.vector_store.azure_search import AccessFilterError
from app.security.permissions import Department, Permission
from app.text_to_sql.catalog import default_catalogs
from app.text_to_sql.memory import build_memory_index, memory_filter
from app.text_to_sql.training import (
    MemoryKind,
    MemoryStatus,
    TrainingError,
    catalog_items,
    pending_item,
    required_permission_for_sql,
)

HR = default_catalogs()[Department.HR]


def test_catalog_items_cover_every_example_table_and_note() -> None:
    for catalog in default_catalogs().values():
        items = catalog_items(catalog)
        kinds = [i.kind for i in items]

        assert kinds.count(MemoryKind.QUESTION_SQL) == len(catalog.examples)
        assert {i.title for i in items if i.kind is MemoryKind.DDL} == set(catalog.tables)
        assert all(i.status is MemoryStatus.APPROVED for i in items)
        assert len({i.id for i in items}) == len(items)


def test_sensitive_hr_items_require_sensitive_permission() -> None:
    items = catalog_items(HR)
    sensitive = {
        (i.kind, i.title) for i in items if i.required_permission is Permission.HR_SENSITIVE_READ
    }

    assert (MemoryKind.DDL, "HumanResources.EmployeePayHistory") in sensitive
    assert (MemoryKind.DOCUMENTATION, "current pay rate") in sensitive
    assert any(k is MemoryKind.QUESTION_SQL and "pay rate" in t for k, t in sensitive)
    # Every table also has a base-level variant unless it is gated entirely.
    base_ddl = {
        i.title
        for i in items
        if i.kind is MemoryKind.DDL and i.required_permission is Permission.HR_READ
    }
    assert "HumanResources.EmployeePayHistory" not in base_ddl
    assert "HumanResources.Employee" in base_ddl


def test_base_level_ddl_never_mentions_sensitive_columns() -> None:
    base = [
        i
        for i in catalog_items(HR)
        if i.kind is MemoryKind.DDL and i.required_permission is Permission.HR_READ
    ]

    text = " ".join(i.content for i in base)
    for column in ("Gender", "BirthDate", "MaritalStatus", "FirstName", "Rate "):
        assert column not in text


def test_required_permission_is_the_weakest_level_that_validates() -> None:
    headcount = "SELECT COUNT(*) AS n FROM HumanResources.Employee AS e"
    pay = "SELECT AVG(p.Rate) AS r FROM HumanResources.EmployeePayHistory AS p HAVING COUNT(*) >= 5"

    assert required_permission_for_sql(headcount, HR)[0] is Permission.HR_READ
    assert required_permission_for_sql(pay, HR) == (
        Permission.HR_SENSITIVE_READ,
        ("humanresources.employeepayhistory",),
    )
    with pytest.raises(TrainingError):
        required_permission_for_sql(
            "SELECT e.NationalIDNumber FROM HumanResources.Employee AS e", HR
        )


def test_pending_items_are_pending_and_deduplicated_by_question_and_sql() -> None:
    sql = "SELECT COUNT(*) AS n FROM HumanResources.Employee AS e"

    first = pending_item("How many employees?", sql, HR, "user-1")
    again = pending_item("  how MANY employees? ", sql, HR, "user-2")

    assert first.status is MemoryStatus.PENDING
    assert first.id == again.id
    assert first.required_permission is Permission.HR_READ


def test_memory_filter_restricts_department_permission_and_status() -> None:
    query = memory_filter(
        Department.HR, {Permission.HR_READ, Permission.SALES_READ}, MemoryStatus.APPROVED
    )

    assert query == (
        "department eq 'HR' and search.in(required_permission, 'hr:read,sales:read', ',') "
        "and status eq 'approved'"
    )
    with pytest.raises(AccessFilterError):
        memory_filter(Department.HR, set(), MemoryStatus.APPROVED)


def test_fields_used_in_memory_filters_are_filterable() -> None:
    fields = {f.name: f for f in build_memory_index("edi-sql-memory", 8).fields}
    # memory_filter, list_by_status and pending_count_since (daily pending limit).
    for name in ("kind", "department", "required_permission", "status", "created_by", "created_at"):
        assert fields[name].filterable, name
