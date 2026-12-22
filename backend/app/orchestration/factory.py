"""Builds the assistant from settings: router, retriever, models, checkpointer and store."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from langgraph.cache.memory import InMemoryCache
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.postgres.aio import AsyncPostgresStore
from langgraph.types import Checkpointer

from app.agents.routing.contracts import Router
from app.agents.routing.jev import FallbackRouter, JevRouter, LlmRouter, RouterUnavailableError
from app.agents.shared.context import AgentServices
from app.agents.shared.llm import ModelNotConfiguredError, build_chat_model, model_label
from app.config import CheckpointerKind, RouterFallback, Settings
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

        primary: JevRouter | None = None
        try:
            primary = JevRouter(
                settings.router_model,
                department_threshold=settings.assistant.department_threshold,
            )
            stack.push_async_callback(primary.aclose)
        except RouterUnavailableError:
            logger.warning("Jev router not configured; routing falls back per policy")
        fallback: Router | None = None
        if settings.router_model.fallback is RouterFallback.SPECIALIST_LLM:
            fallback = LlmRouter(
                answer_model,
                model_label(settings.answer_model),
                threshold=settings.assistant.department_threshold,
                min_confidence=settings.router_model.min_confidence,
            )
        router = FallbackRouter(primary, settings.router_model.fallback, fallback)

        checkpointer: Checkpointer
        store: BaseStore
        if settings.assistant.checkpointer is CheckpointerKind.POSTGRES:
            dsn = settings.database.postgres_dsn
            if dsn is None:  # also rejected by Settings validation
                raise AssistantNotConfiguredError("PostgreSQL checkpointer needs a DSN")
            conninfo = postgres_conninfo(dsn.get_secret_value())
            saver = await stack.enter_async_context(AsyncPostgresSaver.from_conn_string(conninfo))
            await saver.setup()
            pg_store = await stack.enter_async_context(
                AsyncPostgresStore.from_conn_string(conninfo)
            )
            await pg_store.setup()
            checkpointer, store = saver, pg_store
        else:
            checkpointer, store = InMemorySaver(), InMemoryStore()

        services = AgentServices(
            router=router,
            retriever=DepartmentRetriever(embedder, search, settings.search.top_k),
            rag_model=rag_model,
            answer_model=answer_model,
            settings=settings.assistant,
        )
        graph = build_graph(checkpointer=checkpointer, store=store, cache=InMemoryCache())
        logger.info(
            "Assistant ready",
            extra={
                "checkpointer": settings.assistant.checkpointer.value,
                "router_primary": "jev" if primary else "none",
                "router_fallback": settings.router_model.fallback.value,
            },
        )
        yield AssistantService(graph, services)
