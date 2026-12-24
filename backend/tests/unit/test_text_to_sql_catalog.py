from pathlib import Path
from typing import Any

import pytest
import yaml

from app.security.permissions import Department, Principal
from app.text_to_sql.catalog import (
    CATALOG_DIR,
    CatalogError,
    DepartmentCatalog,
    default_catalogs,
    load_catalog,
    schema_snapshot,
)

HR_ANALYST = Principal(subject="h", roles=frozenset({"hr_analyst"}))
HR_MANAGER = Principal(subject="m", roles=frozenset({"hr_manager"}))
SALES_ANALYST = Principal(subject="s", roles=frozenset({"sales_analyst"}))


def raw(department: str = "HR", tables: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "department": department,
        "description": "test",
        "tables": tables
        or {"HumanResources.Department": {"columns": {"Name": {"type": "nvarchar"}}}},
    }


def test_shipped_catalogs_load():
    catalogs = default_catalogs()

    assert set(catalogs) == set(Department)
    assert all(c.examples for c in catalogs.values())


def test_never_available_columns_are_not_in_the_catalogs():
    allow = {d: c.column_allowlist() for d, c in default_catalogs().items()}

    assert "nationalidnumber" not in allow[Department.HR]["humanresources.employee"]
    assert "creditcardid" not in allow[Department.SALES]["sales.salesorderheader"]
    assert "sales.creditcard" not in allow[Department.SALES]
    assert "bonus" not in allow[Department.SALES]["sales.salesperson"]
    assert "humanresources.jobcandidate" not in allow[Department.HR]
    assert not any(t.startswith("person.") for a in allow.values() for t in a)


def test_sensitive_hr_data_is_only_visible_with_sensitive_permission():
    catalog = default_catalogs()[Department.HR]

    analyst = catalog.visible_to(HR_ANALYST).column_allowlist()
    manager = catalog.visible_to(HR_MANAGER).column_allowlist()

    assert "humanresources.employeepayhistory" not in analyst
    assert "gender" not in analyst["humanresources.employee"]
    assert "firstname" not in analyst["humanresources.vemployeedepartment"]
    assert "humanresources.employeepayhistory" in manager
    assert {"gender", "birthdate"} <= manager["humanresources.employee"]


def test_relationships_to_hidden_columns_are_dropped():
    visible = default_catalogs()[Department.HR].visible_to(HR_ANALYST)

    assert not any("EmployeePayHistory" in r for r in visible.relationships)


def test_catalog_requires_department_access():
    with pytest.raises(PermissionError):
        default_catalogs()[Department.HR].visible_to(SALES_ANALYST)


def test_tables_outside_the_department_schemas_are_rejected():
    with pytest.raises(ValueError, match="not allowed for department"):
        DepartmentCatalog.model_validate(
            raw(tables={"Sales.SalesOrderHeader": {"columns": {"OrderDate": {"type": "datetime"}}}})
        )


def test_permissions_of_other_departments_are_rejected():
    tables = {
        "Sales.Store": {
            "columns": {"Name": {"type": "nvarchar", "permission": "hr:sensitive:read"}}
        }
    }
    with pytest.raises(ValueError, match="permission"):
        DepartmentCatalog.model_validate(raw("SALES", tables))


def test_relationships_must_reference_catalog_columns():
    data = raw() | {"relationships": ["HumanResources.Department.Name = HumanResources.Employee.X"]}

    with pytest.raises(ValueError, match="unknown column"):
        DepartmentCatalog.model_validate(data)


def test_load_catalog_rejects_wrong_department_file(tmp_path: Path):
    (tmp_path / "sales.yaml").write_text(yaml.safe_dump(raw("HR")), encoding="utf-8")

    with pytest.raises(CatalogError, match="declares department"):
        load_catalog(Department.SALES, tmp_path)


def test_ddl_quotes_reserved_column_names():
    ddl = load_catalog(Department.SALES, CATALOG_DIR).ddl("Sales.SalesTerritory")

    assert "[Group] nvarchar" in ddl
    assert ddl.startswith("-- Sales territories")


def test_schema_snapshot_covers_every_catalog_column():
    snapshot = schema_snapshot()
    for catalog in default_catalogs().values():
        for table, columns in catalog.column_allowlist().items():
            assert table in snapshot, table
            assert columns <= snapshot[table], (table, columns - snapshot[table])
        # Hidden columns are known to the validator, so they resolve to their real table.
        policy = catalog.sql_policy()
        assert set(policy.known) == set(policy.allowed)


def test_aggregate_only_columns_are_flagged_for_pay_and_personal_attributes():
    policy = default_catalogs()[Department.HR].visible_to(HR_MANAGER).sql_policy()

    assert policy.aggregate_only == {
        "humanresources.employeepayhistory.rate",
        "humanresources.employee.gender",
        "humanresources.employee.birthdate",
        "humanresources.employee.maritalstatus",
    }
