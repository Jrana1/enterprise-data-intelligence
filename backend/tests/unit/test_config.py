from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import ModelRole, Settings


def test_model_roles_are_configured_independently(monkeypatch):
    monkeypatch.setenv("EDI_ROUTER_MODEL__PROVIDER", "typesafe")
    monkeypatch.setenv("EDI_ROUTER_MODEL__MODEL", "jev-latest")
    monkeypatch.setenv("EDI_SQL_MODEL__PROVIDER", "mistral")
    monkeypatch.setenv("EDI_SQL_MODEL__MODEL", "some-mistral-model")
    monkeypatch.setenv("EDI_SQL_MODEL__TEMPERATURE", "0.1")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.model_endpoint(ModelRole.ROUTER).model == "jev-latest"
    assert s.sql_model.temperature == 0.1
    assert not s.model_endpoint(ModelRole.RAG).is_configured


def test_env_example_loads_with_blank_values():
    env_example = Path(__file__).resolve().parents[3] / ".env.example"
    s = Settings(_env_file=env_example)  # type: ignore[call-arg]
    assert s.embedding_model.dimensions == 1024
    assert s.embedding_model.api_key is None
    assert s.router_model.model == "jev-latest"


def test_production_requires_identity_provider():
    with pytest.raises(ValidationError, match="ISSUER_URL"):
        Settings(_env_file=None, environment="production")  # type: ignore[call-arg]


def test_postgres_checkpointer_requires_postgres_dsn():
    with pytest.raises(ValidationError, match="POSTGRES_DSN"):
        Settings(_env_file=None, assistant={"checkpointer": "postgres"})  # type: ignore[call-arg]


def test_production_rejects_wildcard_cors():
    with pytest.raises(ValidationError, match="Wildcard"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            environment="production",
            auth={"issuer_url": "https://idp.example.com/realms/edi", "audience": "edi-api"},
            cors_origins=["*"],
        )
