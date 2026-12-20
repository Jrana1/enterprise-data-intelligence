"""Centralised, environment-driven configuration.

No model names, endpoints, or credentials are hard-coded here. Every value is supplied via
environment variables (prefix ``EDI_``, nested delimiter ``__``), e.g.::

    EDI_ROUTER_MODEL__PROVIDER=typesafe
    EDI_ROUTER_MODEL__MODEL=jev-latest
    EDI_SQL_MODEL__PROVIDER=mistral
"""

import os
from enum import StrEnum
from functools import lru_cache
from typing import Literal, Self

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Environment variables set automatically by hosting platforms (Azure Container Apps, App Service,
# Kubernetes). Their presence means "not a developer workstation", whatever EDI_ENVIRONMENT says.
HOSTING_MARKERS = ("CONTAINER_APP_NAME", "WEBSITE_SITE_NAME", "KUBERNETES_SERVICE_HOST")


class ModelRole(StrEnum):
    ROUTER = "router"
    SQL = "sql"
    RAG = "rag"
    ANSWER = "answer"
    EMBEDDING = "embedding"


class RouterFallback(StrEnum):
    """Behaviour when the routing model is unavailable or not confident enough.

    ``FAIL_CLOSED`` returns UNKNOWN/CLARIFICATION. ``SPECIALIST_LLM`` uses the answer model with
    structured output; it must be opted into explicitly and is surfaced in traces.
    """

    FAIL_CLOSED = "fail_closed"
    SPECIALIST_LLM = "specialist_llm"


class ModelEndpointSettings(BaseModel):
    """Connection settings shared by all model roles."""

    provider: str | None = None
    model: str | None = None
    base_url: AnyHttpUrl | None = None
    api_key: SecretStr | None = None
    timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    max_retries: int = Field(default=2, ge=0, le=10)
    requests_per_minute: int | None = Field(default=None, gt=0)

    @property
    def is_configured(self) -> bool:
        return bool(self.provider and self.model)

    def public_summary(self) -> dict[str, str | bool | None]:
        """Non-sensitive description suitable for monitoring endpoints."""
        return {"provider": self.provider, "model": self.model, "configured": self.is_configured}


class GenerativeModelSettings(ModelEndpointSettings):
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)


class RouterModelSettings(ModelEndpointSettings):
    min_confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    fallback: RouterFallback = RouterFallback.FAIL_CLOSED


class EmbeddingModelSettings(ModelEndpointSettings):
    dimensions: int | None = Field(default=None, gt=0, le=16000)


class AuthSettings(BaseModel):
    issuer_url: AnyHttpUrl | None = None
    # Separate JWKS URL lets containers reach the IdP on an internal hostname while the
    # issuer claim keeps the browser-facing URL.
    jwks_url: AnyHttpUrl | None = None
    audience: str | None = None
    algorithms: list[str] = Field(default_factory=lambda: ["RS256"])
    roles_claim: str = "realm_access.roles"
    leeway_seconds: int = Field(default=30, ge=0, le=300)
    jwks_cache_seconds: int = Field(default=300, ge=0)
    # Local development only: requests without a bearer token from loopback get a principal with
    # these roles. Rejected unless EDI_ENVIRONMENT=local (see Settings validator).
    dev_user_roles: list[str] = Field(default_factory=list, max_length=10)

    @property
    def is_configured(self) -> bool:
        return self.issuer_url is not None and bool(self.audience)

    @property
    def resolved_jwks_url(self) -> str | None:
        if self.jwks_url is not None:
            return str(self.jwks_url)
        if self.issuer_url is None:
            return None
        return f"{str(self.issuer_url).rstrip('/')}/protocol/openid-connect/certs"

    @model_validator(mode="after")
    def _reject_symmetric_algorithms(self) -> Self:
        if not self.algorithms or any(
            a.upper().startswith("HS") or a == "none" for a in self.algorithms
        ):
            raise ValueError("Only asymmetric JWT algorithms are permitted")
        return self


class DatabaseSettings(BaseModel):
    mssql_dsn: SecretStr | None = None
    postgres_dsn: SecretStr | None = None
    query_timeout_seconds: int = Field(default=30, gt=0, le=300)
    max_result_rows: int = Field(default=5000, gt=0, le=100_000)
    # Concurrent SQL statements per API process; keep low for small databases (Azure SQL Basic).
    max_concurrent_queries: int = Field(default=8, ge=1, le=64)
    # Seconds to reuse identical query results (same SQL + parameters); 0 disables caching.
    # Suitable for read-only, slowly changing data such as the AdventureWorks sample.
    result_cache_seconds: int = Field(default=0, ge=0, le=86_400)


class TelemetrySettings(BaseModel):
    enabled: bool = False
    service_name: str = "edi-backend"
    otlp_endpoint: AnyHttpUrl | None = None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="EDI_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    cors_origins: list[str] = Field(default_factory=list)

    auth: AuthSettings = Field(default_factory=AuthSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)

    router_model: RouterModelSettings = Field(default_factory=RouterModelSettings)
    sql_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)
    rag_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)
    answer_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)
    embedding_model: EmbeddingModelSettings = Field(default_factory=EmbeddingModelSettings)

    @model_validator(mode="after")
    def _validate_deployed_environments(self) -> Self:
        if self.auth.dev_user_roles:
            if self.environment != "local":
                raise ValueError(
                    "EDI_AUTH__DEV_USER_ROLES is only allowed when EDI_ENVIRONMENT=local"
                )
            hosted_on = [name for name in HOSTING_MARKERS if os.environ.get(name)]
            if hosted_on:
                raise ValueError(
                    "EDI_AUTH__DEV_USER_ROLES is not allowed on a hosting platform "
                    f"(detected {', '.join(hosted_on)})"
                )
        if self.environment in {"staging", "production"}:
            if not self.auth.is_configured:
                raise ValueError("EDI_AUTH__ISSUER_URL and EDI_AUTH__AUDIENCE are required")
            if "*" in self.cors_origins:
                raise ValueError("Wildcard CORS origins are not allowed outside local/test")
        return self

    def model_endpoint(self, role: ModelRole) -> ModelEndpointSettings:
        mapping: dict[ModelRole, ModelEndpointSettings] = {
            ModelRole.ROUTER: self.router_model,
            ModelRole.SQL: self.sql_model,
            ModelRole.RAG: self.rag_model,
            ModelRole.ANSWER: self.answer_model,
            ModelRole.EMBEDDING: self.embedding_model,
        }
        return mapping[role]


@lru_cache
def get_settings() -> Settings:
    return Settings()
