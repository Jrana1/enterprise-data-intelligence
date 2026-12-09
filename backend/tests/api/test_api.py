def test_liveness_is_public_and_has_security_headers(client):
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Request-ID"]


def test_valid_request_id_is_propagated_and_invalid_replaced(client):
    assert (
        client.get("/health/live", headers={"X-Request-ID": "abcd1234-ef"}).headers["X-Request-ID"]
        == "abcd1234-ef"
    )
    replaced = client.get("/health/live", headers={"X-Request-ID": "bad id\r\ninjected"})
    assert replaced.headers["X-Request-ID"] != "bad id\r\ninjected"


def test_me_requires_bearer_token(client):
    response = client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "http_401"


def test_me_rejects_invalid_token(client):
    assert (
        client.get("/api/v1/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401
    )


def test_me_returns_permissions_and_departments(client, make_token):
    token = make_token(["sales_analyst", "knowledge_admin"])
    body = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["departments"] == ["SALES"]
    assert body["permissions"] == ["knowledge:manage", "sales:read"]


def test_model_summary_requires_monitoring_permission(client, make_token):
    token = make_token(["executive"])
    response = client.get("/api/v1/platform/models", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403


def test_model_summary_never_leaks_secrets(client, make_token):
    token = make_token(["platform_admin"])
    response = client.get("/api/v1/platform/models", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert "secret" not in response.text
    roles = {item["role"]: item for item in response.json()}
    assert roles["router"] == {
        "role": "router",
        "provider": "typesafe",
        "model": "jev-test",
        "configured": True,
    }
    assert roles["embedding"]["configured"] is False


def test_unhandled_errors_do_not_leak_details(client, settings, verifier):
    app = client.app

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("database password is hunter2")

    response = client.get("/boom", headers={"X-Request-ID": "trace-500-abc"})
    assert response.status_code == 500
    assert "hunter2" not in response.text
    assert response.json()["error"] == {
        "code": "internal_error",
        "message": "An unexpected error occurred",
        "request_id": "trace-500-abc",
    }
    assert response.headers["X-Request-ID"] == "trace-500-abc"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_server_errors_keep_cors_headers(settings, verifier):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(
        settings.model_copy(update={"cors_origins": ["http://localhost:5173"]}), verifier
    )

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    response = TestClient(app, raise_server_exceptions=False).get(
        "/boom", headers={"Origin": "http://localhost:5173"}
    )
    assert response.status_code == 500
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
