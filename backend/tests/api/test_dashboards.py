import pytest
from fastapi.testclient import TestClient

from app.config import AuthSettings, Settings
from app.main import create_app
from tests.unit.test_sales_dashboard import FakeExecutor, _executor

SUMMARY = "/api/v1/dashboards/sales/summary"
FILTERS = "/api/v1/dashboards/sales/filters"


@pytest.fixture
def executor() -> FakeExecutor:
    return _executor()


@pytest.fixture
def dashboard_client(settings, verifier, executor) -> TestClient:
    return TestClient(create_app(settings, verifier, executor), raise_server_exceptions=False)


def _auth(make_token, roles):
    return {"Authorization": f"Bearer {make_token(roles)}"}


@pytest.mark.parametrize("path", [SUMMARY, FILTERS])
def test_sales_dashboard_requires_authentication(dashboard_client, path):
    response = dashboard_client.get(path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "http_401"


@pytest.mark.parametrize("roles", [["hr_manager"], ["purchasing_analyst"], ["platform_admin"], []])
@pytest.mark.parametrize("path", [SUMMARY, FILTERS])
def test_sales_dashboard_forbidden_without_sales_permission(
    dashboard_client, make_token, executor, roles, path
):
    response = dashboard_client.get(path, headers=_auth(make_token, roles))
    assert response.status_code == 403
    assert executor.calls == []


@pytest.mark.parametrize("roles", [["sales_analyst"], ["executive"]])
def test_sales_summary_returns_kpis_breakdowns_and_definitions(dashboard_client, make_token, roles):
    response = dashboard_client.get(
        SUMMARY,
        params={"start_date": "2014-01-01", "end_date": "2014-06-30", "territory_id": 4},
        headers=_auth(make_token, roles),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["period"] == {"start": "2014-01-01", "end": "2014-06-30"}
    assert body["previous_period"] == {"start": "2013-07-04", "end": "2013-12-31"}
    assert body["filters"] == {"territory_id": 4, "category_id": None}
    assert [k["id"] for k in body["kpis"]] == [
        "revenue",
        "orders",
        "average_order_value",
        "units",
        "customers",
    ]
    assert all(k["definition"] for k in body["kpis"])
    assert body["currency"] == "USD"
    assert "fictional" in body["data_source"]


def test_sales_filters_return_options_and_data_bounds(dashboard_client, make_token):
    response = dashboard_client.get(FILTERS, headers=_auth(make_token, ["sales_analyst"]))
    assert response.status_code == 200
    assert response.json()["data_end"] == "2014-06-30"


@pytest.mark.parametrize(
    "params",
    [
        {"start_date": "2014-01-01"},
        {"end_date": "2014-01-01"},
        {"start_date": "2014-02-01", "end_date": "2014-01-01"},
        {"start_date": "2000-01-01", "end_date": "2014-01-01"},
        {"start_date": "not-a-date", "end_date": "2014-01-01"},
        {"start_date": "0001-01-02", "end_date": "0001-01-05"},
        {"start_date": "9999-12-01", "end_date": "9999-12-31"},
        {"start_date": "1899-12-31", "end_date": "1900-01-10"},
        {"territory_id": 0},
        {"category_id": "1; DROP TABLE x"},
    ],
)
def test_sales_summary_rejects_invalid_parameters(dashboard_client, make_token, executor, params):
    response = dashboard_client.get(
        SUMMARY, params=params, headers=_auth(make_token, ["sales_analyst"])
    )
    assert response.status_code == 422
    assert executor.calls == []


def test_sales_dashboard_returns_503_without_configured_database(client, make_token):
    response = client.get(SUMMARY, headers=_auth(make_token, ["sales_analyst"]))
    assert response.status_code == 503
    assert response.json()["error"]["message"] == "Data source is unavailable"


# --- HR, Purchasing, Overview ------------------------------------------------------------------

HR_SUMMARY = "/api/v1/dashboards/hr/summary"
PURCHASING_SUMMARY = "/api/v1/dashboards/purchasing/summary"
OVERVIEW = "/api/v1/dashboards/overview"


@pytest.fixture
def all_departments_client(settings, verifier) -> TestClient:
    from tests.unit.test_department_dashboards import _all_rows

    return TestClient(
        create_app(settings, verifier, FakeExecutor(_all_rows())), raise_server_exceptions=False
    )


@pytest.mark.parametrize(
    "path",
    [
        HR_SUMMARY,
        "/api/v1/dashboards/hr/filters",
        PURCHASING_SUMMARY,
        "/api/v1/dashboards/purchasing/filters",
        OVERVIEW,
    ],
)
def test_department_dashboards_require_authentication(all_departments_client, path):
    assert all_departments_client.get(path).status_code == 401


@pytest.mark.parametrize(
    ("path", "roles"),
    [
        (HR_SUMMARY, ["sales_analyst"]),
        (HR_SUMMARY, ["purchasing_analyst", "knowledge_admin"]),
        ("/api/v1/dashboards/hr/filters", ["sales_analyst"]),
        (PURCHASING_SUMMARY, ["hr_manager"]),
        ("/api/v1/dashboards/purchasing/filters", ["sales_analyst"]),
        (OVERVIEW, ["platform_admin"]),
        (OVERVIEW, ["knowledge_admin"]),
        (OVERVIEW, []),
    ],
)
def test_department_dashboards_forbidden_without_department_permission(
    all_departments_client, make_token, path, roles
):
    response = all_departments_client.get(path, headers=_auth(make_token, roles))
    assert response.status_code == 403


def test_hr_summary_hides_sensitive_insights_from_hr_analysts(all_departments_client, make_token):
    analyst = all_departments_client.get(HR_SUMMARY, headers=_auth(make_token, ["hr_analyst"]))
    assert analyst.status_code == 200
    assert analyst.json()["sensitive"] is None
    assert analyst.json()["sensitive_access"] is False
    assert "average_hourly_rate" not in analyst.text

    manager = all_departments_client.get(HR_SUMMARY, headers=_auth(make_token, ["hr_manager"]))
    assert manager.json()["sensitive"]["min_group_size"] == 5


def test_executive_has_no_sensitive_hr_access(all_departments_client, make_token):
    body = all_departments_client.get(HR_SUMMARY, headers=_auth(make_token, ["executive"])).json()
    assert body["sensitive"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"start_date": "2014-01-01"},
        {"start_date": "2014-02-01", "end_date": "2014-01-01"},
        {"start_date": "9999-12-01", "end_date": "9999-12-31"},
        {"vendor_id": 0},
        {"category_id": "x"},
    ],
)
def test_purchasing_summary_rejects_invalid_parameters(all_departments_client, make_token, params):
    response = all_departments_client.get(
        PURCHASING_SUMMARY, params=params, headers=_auth(make_token, ["purchasing_analyst"])
    )
    assert response.status_code == 422


def test_hr_summary_rejects_invalid_department(all_departments_client, make_token):
    response = all_departments_client.get(
        HR_SUMMARY, params={"department_id": -1}, headers=_auth(make_token, ["hr_analyst"])
    )
    assert response.status_code == 422


def test_purchasing_summary_returns_kpis_with_trend_direction(all_departments_client, make_token):
    response = all_departments_client.get(
        PURCHASING_SUMMARY,
        params={"start_date": "2013-10-01", "end_date": "2014-09-22", "vendor_id": 1492},
        headers=_auth(make_token, ["purchasing_analyst"]),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["filters"] == {"vendor_id": 1492, "category_id": None}
    kpis = {k["id"]: k for k in body["kpis"]}
    assert kpis["rejection_rate"]["higher_is_better"] is False
    assert kpis["spend"]["higher_is_better"] is None


@pytest.mark.parametrize(
    ("path", "role", "key", "expected"),
    [
        ("/api/v1/dashboards/hr/filters", "hr_analyst", "as_of", "2013-11-14"),
        ("/api/v1/dashboards/purchasing/filters", "purchasing_analyst", "data_end", "2014-09-22"),
    ],
)
def test_department_filter_options(all_departments_client, make_token, path, role, key, expected):
    response = all_departments_client.get(path, headers=_auth(make_token, [role]))
    assert response.status_code == 200
    assert response.json()[key] == expected


@pytest.mark.parametrize(
    ("path", "role"),
    [
        (HR_SUMMARY, "hr_analyst"),
        (PURCHASING_SUMMARY, "purchasing_analyst"),
        (OVERVIEW, "executive"),
    ],
)
def test_department_dashboards_return_503_without_configured_database(
    client, make_token, path, role
):
    response = client.get(path, headers=_auth(make_token, [role]))
    assert response.status_code == 503


def test_overview_is_scoped_to_permitted_departments(all_departments_client, make_token):
    sales_only = all_departments_client.get(
        OVERVIEW, headers=_auth(make_token, ["sales_analyst"])
    ).json()
    assert [d["department"] for d in sales_only["departments"]] == ["SALES"]
    assert sales_only["comparison"] is None

    executive = all_departments_client.get(
        OVERVIEW, headers=_auth(make_token, ["executive"])
    ).json()
    assert [d["department"] for d in executive["departments"]] == ["SALES", "PURCHASING", "HR"]
    assert executive["comparison"]["period"] == {"start": "2013-07-01", "end": "2014-06-30"}


# --- Local development authentication bypass -------------------------------------------------


def _local_settings(roles: list[str]) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="local",
        auth=AuthSettings(dev_user_roles=roles),
    )


def test_dev_bypass_is_rejected_outside_local_environment():
    with pytest.raises(ValueError, match="only allowed when EDI_ENVIRONMENT=local"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            environment="test",
            auth=AuthSettings(dev_user_roles=["executive"]),
        )


def test_dev_bypass_grants_configured_roles_to_loopback_requests_without_token(executor):
    app = create_app(_local_settings(["sales_analyst"]), sql_executor=executor)
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://localhost")
    me = client.get("/api/v1/me").json()
    assert me["subject"] == "local-dev-user"
    assert me["permissions"] == ["sales:read"]
    assert client.get(SUMMARY).status_code == 200
    assert client.get("/api/v1/platform/models").status_code == 403


def test_dev_bypass_does_not_apply_to_non_loopback_clients(executor):
    app = create_app(_local_settings(["executive"]), sql_executor=executor)
    client = TestClient(app, client=("10.0.0.7", 50000))
    assert client.get("/api/v1/me").status_code == 401


def test_dev_bypass_is_off_when_no_roles_are_configured(executor):
    app = create_app(_local_settings([]), sql_executor=executor)
    client = TestClient(app, client=("127.0.0.1", 50000))
    assert client.get("/api/v1/me").status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "attacker.example:8000"},  # DNS rebinding: loopback peer, foreign Host
        {"X-Forwarded-For": "203.0.113.9"},  # same-host proxy forwarding a remote caller
        {"X-Forwarded-For": "127.0.0.1"},
        {"Forwarded": "for=203.0.113.9"},
        {"X-Real-IP": "203.0.113.9"},
    ],
)
def test_dev_bypass_rejects_rebinding_and_proxied_requests(executor, headers):
    app = create_app(_local_settings(["executive"]), sql_executor=executor)
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://localhost")
    assert client.get("/api/v1/me").status_code == 200
    assert client.get("/api/v1/me", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "marker", ["CONTAINER_APP_NAME", "WEBSITE_SITE_NAME", "KUBERNETES_SERVICE_HOST"]
)
def test_dev_bypass_is_rejected_on_hosting_platforms_even_in_local_environment(monkeypatch, marker):
    monkeypatch.setenv(marker, "ca-edi-dev-backend")
    with pytest.raises(ValueError, match="not allowed on a hosting platform"):
        _local_settings(["executive"])
