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
from app.agents.shared.context import AgentServices
from app.agents.shared.llm import ModelNotConfiguredError, build_chat_model, model_label
from app.config import CheckpointerKind, RouterFallback, Settings
from app.observability.langsmith import build_tracing
from app.orchestration.checkpointing import BoundedInMemorySaver, postgres_persistence
from app.orchestration.graph import build_graph
from app.orchestration.service import AssistantService
from app.rag.embeddings.factory import EmbeddingConfigurationError, build_embeddings
from app.rag.retrieval.retriever import DepartmentRetriever
from app.rag.vector_store.azure_search import AzureSearchStore, SearchStoreError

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
            },
        )
        yield AssistantService(graph, services, tracing)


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
