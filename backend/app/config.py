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
    GUARD = "guard"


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


class LangSmithContent(StrEnum):
    # Run tree, timings, models, token usage, errors and tags; no inputs or outputs.
    METADATA = "metadata"
    # Prompts, retrieved documents, answers and model reasoning. Local development only.
    FULL = "full"


class LangSmithSettings(BaseModel):
    """LangSmith tracing of the assistant graph (attached per run, not via global env vars)."""

    enabled: bool = False
    api_key: SecretStr | None = None
    project: str = Field(default="edi", min_length=1, max_length=100)
    endpoint: AnyHttpUrl | None = None
    content: LangSmithContent = LangSmithContent.METADATA

    @property
    def is_configured(self) -> bool:
        return self.enabled and self.api_key is not None


class SearchSettings(BaseModel):
    """Azure AI Search. Without ``api_key`` the app authenticates with Entra ID
    (DefaultAzureCredential, e.g. the Container App's managed identity)."""

    endpoint: AnyHttpUrl | None = None
    index_name: str = Field(default="edi-knowledge", pattern=r"^[a-z0-9][a-z0-9-]{1,126}$")
    api_key: SecretStr | None = None
    top_k: int = Field(default=6, ge=1, le=50)
    # Candidates fetched per vector query before hybrid fusion.
    vector_k: int = Field(default=30, ge=1, le=200)
    # Name of a semantic configuration on the index; None disables the semantic ranker.
    semantic_configuration: str | None = None
    timeout_seconds: float = Field(default=15.0, gt=0, le=120)

    @property
    def is_configured(self) -> bool:
        return self.endpoint is not None


class DocumentIntelligenceSettings(BaseModel):
    """Azure AI Document Intelligence, used by offline ingestion only."""

    endpoint: AnyHttpUrl | None = None
    api_key: SecretStr | None = None
    model_id: str = "prebuilt-layout"
    timeout_seconds: float = Field(default=600.0, gt=0, le=3600)
    # Free tier (F0): 2 pages and 4 MB (4194304) per request. With a page limit, PDFs are split:
    # the first pages go to Document Intelligence, the rest to Docling. None = no limit (S0).
    max_pages: int | None = Field(default=None, ge=1, le=2000)
    max_request_bytes: int | None = Field(default=None, gt=0)

    @property
    def is_configured(self) -> bool:
        return self.endpoint is not None


class IngestionSettings(BaseModel):
    max_file_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    chunk_max_chars: int = Field(default=3500, ge=500, le=20_000)
    chunk_overlap_chars: int = Field(default=400, ge=0, le=5_000)
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    # Docling (local extraction, optional install): OCR for scanned pages is slower but needed
    # for image-only PDFs.
    docling_ocr: bool = True
    docling_timeout_seconds: float = Field(default=1800.0, gt=0, le=14_400)

    @model_validator(mode="after")
    def _overlap_smaller_than_chunk(self) -> Self:
        if self.chunk_overlap_chars >= self.chunk_max_chars:
            raise ValueError("chunk_overlap_chars must be smaller than chunk_max_chars")
        return self


class ContentSafetySettings(BaseModel):
    """Azure AI Content Safety: Prompt Shields for user prompts and retrieved documents.

    No endpoint = Prompt Shields disabled (logged at start-up). No API key = Entra ID (managed
    identity with the Cognitive Services User role).
    """

    endpoint: AnyHttpUrl | None = None
    api_key: SecretStr | None = None
    api_version: str = Field(default="2024-09-01", pattern=r"^\d{4}-\d{2}-\d{2}(-preview)?$")
    timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    max_retries: int = Field(default=2, ge=0, le=5)
    # Parallel requests per process (F0 allows 5 requests per second).
    max_concurrency: int = Field(default=3, ge=1, le=32)
    # Service unavailable after retries: refuse the request (True) or continue unchecked (False).
    fail_closed: bool = True

    @property
    def is_configured(self) -> bool:
        return self.endpoint is not None


PiiStrategyName = Literal["redact", "mask", "hash", "block"]
_INPUT_PII: dict[str, PiiStrategyName] = {
    "credit_card": "block",
    "iban": "block",
    "us_ssn": "block",
    "email": "redact",
    "phone": "redact",
    "ip": "redact",
}
_OUTPUT_PII: dict[str, PiiStrategyName] = {
    "credit_card": "mask",
    "iban": "redact",
    "us_ssn": "redact",
    # Masking keeps an e-mail's local part (usually the name), so e-mail is redacted.
    "email": "redact",
    "phone": "mask",
}


class GuardrailSettings(BaseModel):
    """Input and output guardrails of the assistant (EDI_GUARDRAILS__*)."""

    # PII in questions, per type (credit_card, iban, us_ssn, email, phone, ip): redact, mask or
    # hash before any model, router or conversation history sees the question, or block (refuse
    # the question). Types not listed are not checked.
    input_pii: dict[str, PiiStrategyName] = Field(default_factory=lambda: dict(_INPUT_PII))
    # Prompt Shields (needs EDI_CONTENT_SAFETY__ENDPOINT): user questions and retrieved passages.
    shield_questions: bool = True
    shield_documents: bool = True
    # PII in answers, result cells and source snippets (same types and strategies, except block).
    # "hash" is an unsalted short SHA-256 (LangChain): not a pseudonymisation of short numbers.
    # Streamed text is held back by a few characters so it can be masked before it is shown.
    output_pii: dict[str, PiiStrategyName] = Field(default_factory=lambda: dict(_OUTPUT_PII))
    # Groundedness check of answers against the cited passages and result tables (needs
    # EDI_GUARD_MODEL__*): annotate = keep the answer with a warning, withhold = replace it.
    groundedness: bool = True
    groundedness_action: Literal["annotate", "withhold"] = "annotate"
    groundedness_max_source_chars: int = Field(default=40_000, ge=1000, le=200_000)

    @model_validator(mode="after")
    def _no_blocking_output(self) -> Self:
        if "block" in self.output_pii.values():
            raise ValueError("output_pii cannot block; use redact, mask or hash")
        return self


class TextToSqlSettings(BaseModel):
    """Text-to-SQL agents (department catalogs, agent memory, validation and execution)."""

    # Azure AI Search index of the SQL agent memory (DDL, documentation, question-SQL pairs);
    # uses the EDI_SEARCH__ endpoint and credentials.
    memory_index: str = Field(default="edi-sql-memory", pattern=r"^[a-z0-9][a-z0-9-]{1,126}$")
    examples_k: int = Field(default=5, ge=0, le=20)
    tables_k: int = Field(default=8, ge=1, le=30)
    documentation_k: int = Field(default=6, ge=0, le=20)
    # Rows returned to the agent and the user (also capped by EDI_DATABASE__MAX_RESULT_ROWS).
    max_result_rows: int = Field(default=500, ge=1, le=100_000)
    # Rows shown to the model for summarizing; all rows go to the user.
    rows_for_model: int = Field(default=30, ge=1, le=200)
    # Generation attempts per question, including corrections after validation/database errors.
    max_attempts: int = Field(default=3, ge=1, le=5)
    # All run_sql calls per question (successful ones included); bounds database load.
    max_queries: int = Field(default=6, ge=1, le=20)
    # Text cells longer than this are cut before they reach the model or the user.
    max_cell_chars: int = Field(default=1000, ge=50, le=100_000)
    # Successful queries are stored as *pending* memory and used only after review.
    save_pending: bool = True
    # Pending queries stored per user and 24 hours (review queue flooding guard).
    pending_per_user_per_day: int = Field(default=20, ge=0, le=1000)
    # Database user the generated SQL runs as (EXECUTE AS USER ... / REVERT), e.g. edi_reader on a
    # local server where the connection itself has more rights. None = the connection's user.
    execute_as_user: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")


class ModelPrice(BaseModel):
    """USD per million tokens, as billed by the provider for this model name."""

    input_per_million: float = Field(ge=0)
    output_per_million: float = Field(ge=0)


class BudgetSettings(BaseModel):
    """Token and cost budgets of the assistant (EDI_BUDGET__*); 0 disables a limit."""

    # All chat model tokens of one question (RAG, SQL, synthesis, guard models).
    question_tokens: int = Field(default=150_000, ge=0)
    # Per user and UTC day (in memory, per process).
    daily_tokens: int = Field(default=1_000_000, ge=0)
    daily_cost_usd: float = Field(default=0.0, ge=0)
    # Prices per model name as reported in the usage metadata, taken from the provider's price
    # list: {"<model>": {"input_per_million": <usd>, "output_per_million": <usd>}}. Models
    # without a price count tokens only (the daily cost limit cannot cover them).
    prices: dict[str, ModelPrice] = Field(default_factory=dict)


class CheckpointerKind(StrEnum):
    MEMORY = "memory"
    POSTGRES = "postgres"


class AssistantSettings(BaseModel):
    """Agentic RAG assistant (LangGraph orchestrator and department agents)."""

    checkpointer: CheckpointerKind = CheckpointerKind.MEMORY
    max_question_chars: int = Field(default=2000, ge=10, le=20_000)
    # Noul probability above which a department is considered relevant to the question.
    department_threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    # Retrieval attempts per department agent (first search + query rewrites).
    max_retrieval_attempts: int = Field(default=2, ge=1, le=5)
    # First search: the question plus (multi_query - 1) model-written variants, fused with RRF;
    # 1 = the question only. Years in the question filter dated documents (undated stay).
    multi_query: int = Field(default=3, ge=1, le=5)
    # Passages kept after fusing the variant searches (they are graded by the RAG model).
    fused_top_k: int = Field(default=8, ge=1, le=30)
    # Conversation turns kept in the prompt context.
    history_turns: int = Field(default=6, ge=0, le=50)
    recursion_limit: int = Field(default=40, ge=10, le=200)
    # Successful Jev routing decisions reused for identical questions; 0 disables the cache.
    routing_cache_seconds: int = Field(default=300, ge=0, le=86_400)
    routing_cache_size: int = Field(default=1000, ge=1, le=100_000)
    # Abuse and cost limits per user (subject), enforced by the API.
    requests_per_minute: int = Field(default=20, ge=1, le=1000)
    max_concurrent_requests: int = Field(default=2, ge=1, le=20)
    # In-memory checkpointer only: least recently used conversations beyond this are dropped.
    memory_max_conversations: int = Field(default=500, ge=1, le=100_000)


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
    langsmith: LangSmithSettings = Field(default_factory=LangSmithSettings)
    search: SearchSettings = Field(default_factory=SearchSettings)
    document_intelligence: DocumentIntelligenceSettings = Field(
        default_factory=DocumentIntelligenceSettings
    )
    ingestion: IngestionSettings = Field(default_factory=IngestionSettings)
    content_safety: ContentSafetySettings = Field(default_factory=ContentSafetySettings)
    guardrails: GuardrailSettings = Field(default_factory=GuardrailSettings)
    assistant: AssistantSettings = Field(default_factory=AssistantSettings)
    text_to_sql: TextToSqlSettings = Field(default_factory=TextToSqlSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)

    router_model: RouterModelSettings = Field(default_factory=RouterModelSettings)
    sql_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)
    rag_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)
    answer_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)
    embedding_model: EmbeddingModelSettings = Field(default_factory=EmbeddingModelSettings)
    # Output guardrail: groundedness check of answers against their sources (structured output).
    guard_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)
    # LLM-as-judge for offline evaluation (app.evaluation) only; never used to answer users.
    # OpenAI-compatible chat endpoint; base_url is required.
    evaluation_model: GenerativeModelSettings = Field(default_factory=GenerativeModelSettings)

    @model_validator(mode="after")
    def _validate_deployed_environments(self) -> Self:
        if (
            self.assistant.checkpointer is CheckpointerKind.POSTGRES
            and self.database.postgres_dsn is None
        ):
            raise ValueError(
                "EDI_ASSISTANT__CHECKPOINTER=postgres requires EDI_DATABASE__POSTGRES_DSN"
            )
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
            if self.langsmith.enabled and self.langsmith.content is LangSmithContent.FULL:
                raise ValueError(
                    "EDI_LANGSMITH__CONTENT=full sends prompts, documents and model reasoning to "
                    "LangSmith and is only allowed when EDI_ENVIRONMENT is local or test"
                )
            if not self.content_safety.is_configured or not self.content_safety.fail_closed:
                raise ValueError(
                    "Prompt Shields must be configured and fail closed in staging/production "
                    "(EDI_CONTENT_SAFETY__ENDPOINT, EDI_CONTENT_SAFETY__FAIL_CLOSED=true)"
                )
        return self

    def model_endpoint(self, role: ModelRole) -> ModelEndpointSettings:
        mapping: dict[ModelRole, ModelEndpointSettings] = {
            ModelRole.ROUTER: self.router_model,
            ModelRole.SQL: self.sql_model,
            ModelRole.RAG: self.rag_model,
            ModelRole.ANSWER: self.answer_model,
            ModelRole.EMBEDDING: self.embedding_model,
            ModelRole.GUARD: self.guard_model,
        }
        return mapping[role]


@lru_cache
def get_settings() -> Settings:
    return Settings()
