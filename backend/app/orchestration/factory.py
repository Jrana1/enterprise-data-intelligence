"""Builds the assistant from settings: router, retriever, models, checkpointer and store."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.types import Checkpointer

from app.agents.routing.contracts import Router
from app.agents.routing.jev import (
    CachingRouter,
    FallbackRouter,
    JevRouter,
    LlmRouter,
    RouterUnavailableError,
)
from app.agents.shared.context import AgentServices, GuardrailServices, SqlServices
from app.agents.shared.llm import ModelNotConfiguredError, build_chat_model, model_label
from app.config import CheckpointerKind, RouterFallback, Settings
from app.database.executor import (
    DataSourceUnavailableError,
    QueryExecutionError,
    ReadOnlySqlExecutor,
)
from app.guardrails.budget import BudgetGuard
from app.guardrails.content_safety import PromptShield
from app.guardrails.pii import PiiPolicy
from app.observability.langsmith import build_tracing
from app.orchestration.checkpointing import BoundedInMemorySaver, postgres_persistence
from app.orchestration.graph import build_graph
from app.orchestration.service import AssistantService
from app.rag.embeddings.factory import (
    DimensionCheckedEmbeddings,
    EmbeddingConfigurationError,
    build_embeddings,
)
from app.rag.retrieval.retriever import DepartmentRetriever
from app.rag.vector_store.azure_search import AzureSearchStore, SearchStoreError
from app.text_to_sql.catalog import default_catalogs
from app.text_to_sql.memory import SqlMemoryStore
from app.text_to_sql.toolbox import LeastPrivilegeError, SqlToolbox

logger = logging.getLogger(__name__)


class AssistantNotConfiguredError(RuntimeError):
    pass


def postgres_conninfo(sqlalchemy_dsn: str) -> str:
    """'postgresql+psycopg://...' (SQLAlchemy style) -> 'postgresql://...' for psycopg."""
    scheme, sep, rest = sqlalchemy_dsn.partition("://")
    return f"{scheme.split('+', 1)[0]}{sep}{rest}"


@asynccontextmanager
async def assistant_lifespan(settings: Settings) -> AsyncIterator[AssistantService | None]:
    """Yields the assistant, or None (with a logged reason) when it is not configured."""
    async with AsyncExitStack() as stack:
        try:
            answer_model = build_chat_model(settings.answer_model, "answer")
            rag_model = build_chat_model(settings.rag_model, "rag")
            embedder = build_embeddings(settings.embedding_model)
            search = AzureSearchStore(settings.search)
        except (ModelNotConfiguredError, EmbeddingConfigurationError, SearchStoreError) as exc:
            logger.warning("Assistant disabled: %s", exc)
            yield None
            return
        stack.push_async_callback(search.close)
        stack.push_async_callback(embedder.aclose)

        primary: JevRouter | None = None
        try:
            primary = JevRouter(
                settings.router_model,
                department_threshold=settings.assistant.department_threshold,
            )
            stack.push_async_callback(primary.aclose)
        except RouterUnavailableError:
            logger.warning("Jev router not configured; routing falls back per policy")
        router = build_router(settings, primary, answer_model)

        checkpointer: Checkpointer
        store: BaseStore
        if settings.assistant.checkpointer is CheckpointerKind.POSTGRES:
            dsn = settings.database.postgres_dsn
            if dsn is None:  # also rejected by Settings validation
                raise AssistantNotConfiguredError("PostgreSQL checkpointer needs a DSN")
            checkpointer, store = await stack.enter_async_context(
                postgres_persistence(postgres_conninfo(dsn.get_secret_value()))
            )
        else:
            checkpointer = BoundedInMemorySaver(
                max_threads=settings.assistant.memory_max_conversations
            )
            store = InMemoryStore()

        services = AgentServices(
            router=router,
            retriever=DepartmentRetriever(embedder, search, settings.search.top_k),
            rag_model=rag_model,
            answer_model=answer_model,
            settings=settings.assistant,
            sql=await build_sql_services(settings, embedder, stack),
            guardrails=build_guardrails(settings, stack),
        )
        graph = build_graph(checkpointer=checkpointer, store=store)
        tracing = build_tracing(settings.langsmith)
        if tracing is not None:
            stack.callback(tracing.flush)
        logger.info(
            "Assistant ready",
            extra={
                "checkpointer": settings.assistant.checkpointer.value,
                "router_primary": "jev" if primary else "none",
                "router_fallback": settings.router_model.fallback.value,
                "text_to_sql": services.sql is not None,
                "prompt_shields": services.guardrails.shield is not None,
                "groundedness_check": services.guardrails.guard_model is not None,
            },
        )
        yield AssistantService(graph, services, tracing, BudgetGuard(settings.budget))


def build_guardrails(settings: Settings, stack: AsyncExitStack) -> GuardrailServices:
    """PII policy for questions and, when configured, Prompt Shields."""
    guards = settings.guardrails
    shield: PromptShield | None = None
    if settings.content_safety.is_configured:
        shield = PromptShield(settings.content_safety)
        stack.push_async_callback(shield.aclose)
    else:
        logger.warning("Prompt Shields disabled: EDI_CONTENT_SAFETY__ENDPOINT is not set")
    guard_model: BaseChatModel | None = None
    if guards.groundedness:
        try:
            guard_model = build_chat_model(settings.guard_model, "guard")
        except ModelNotConfiguredError as exc:
            logger.warning("Groundedness check disabled: %s", exc)
    return GuardrailServices(
        input_pii=PiiPolicy(guards.input_pii),
        shield=shield,
        shield_questions=guards.shield_questions,
        shield_documents=guards.shield_documents,
        output_pii=PiiPolicy(guards.output_pii),
        guard_model=guard_model,
        groundedness_action=guards.groundedness_action,
        groundedness_max_source_chars=guards.groundedness_max_source_chars,
    )


async def build_sql_services(
    settings: Settings, embedder: DimensionCheckedEmbeddings, stack: AsyncExitStack
) -> SqlServices | None:
    """Text-to-SQL agents, or None (with a logged reason): the assistant then uses documents.

    Fails closed: if the database identity for generated SQL could write or change the schema,
    the SQL agents stay disabled.
    """
    if settings.database.mssql_dsn is None:
        logger.warning("Text-to-SQL disabled: EDI_DATABASE__MSSQL_DSN is not set")
        return None
    try:
        model = build_chat_model(settings.sql_model, "sql")
    except ModelNotConfiguredError as exc:
        logger.warning("Text-to-SQL disabled: %s", exc)
        return None
    executor = ReadOnlySqlExecutor(settings.database)
    stack.callback(executor.dispose)
    memory: SqlMemoryStore | None = None
    try:
        memory = SqlMemoryStore(settings.search, settings.text_to_sql, embedder)
        stack.push_async_callback(memory.close)
    except SearchStoreError as exc:
        logger.warning("SQL agent memory disabled: %s", exc)
    toolbox = SqlToolbox(
        default_catalogs(), executor, memory, settings.text_to_sql, settings.database
    )
    try:
        await toolbox.verify_least_privilege()
    except LeastPrivilegeError as exc:
        logger.error("Text-to-SQL disabled: %s", exc)
        return None
    except (DataSourceUnavailableError, QueryExecutionError) as exc:
        logger.warning("Text-to-SQL disabled: database unavailable (%s)", type(exc).__name__)
        return None
    return SqlServices(toolbox=toolbox, model=model)


def build_router(settings: Settings, primary: Router | None, answer_model: BaseChatModel) -> Router:
    """Jev behind the explicit fallback policy with time budgets; Jev answers are cached."""
    router_settings = settings.router_model
    assistant = settings.assistant
    fallback: Router | None = None
    if router_settings.fallback is RouterFallback.SPECIALIST_LLM:
        fallback = LlmRouter(
            answer_model,
            model_label(settings.answer_model),
            threshold=assistant.department_threshold,
            min_confidence=router_settings.min_confidence,
        )
    # Budget for the whole Jev call including retries and back-off.
    primary_budget = router_settings.timeout_seconds * (router_settings.max_retries + 1) + 5
    router: Router = FallbackRouter(
        primary,
        router_settings.fallback,
        fallback,
        primary_timeout=primary_budget,
        fallback_timeout=settings.answer_model.timeout_seconds + 5,
    )
    if assistant.routing_cache_seconds > 0:
        router = CachingRouter(
            router,
            ttl_seconds=assistant.routing_cache_seconds,
            max_entries=assistant.routing_cache_size,
        )
    return router
