"""Checkpointer/store construction: typed serializer, bounded memory, pooled PostgreSQL."""

import threading
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata, CheckpointTuple
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

# Application types stored in checkpoints. Registering them keeps checkpoints loadable when
# LangGraph blocks unregistered types (LANGGRAPH_STRICT_MSGPACK) and prevents arbitrary classes
# from being instantiated when a checkpoint is read.
CHECKPOINT_TYPES: tuple[tuple[str, str], ...] = (
    ("app.agents.routing.contracts", "RoutingDecision"),
    ("app.agents.routing.contracts", "DepartmentRoute"),
    ("app.agents.routing.contracts", "Capability"),
    ("app.agents.shared.schemas", "DepartmentResult"),
    ("app.agents.shared.schemas", "AgentStatus"),
    ("app.agents.shared.schemas", "Citation"),
    ("app.agents.shared.schemas", "SqlData"),
    ("app.agents.shared.schemas", "ChartSpec"),
    ("app.orchestration.state", "FinalAnswer"),
    ("app.orchestration.state", "AnswerStatus"),
    ("app.orchestration.state", "RefusalReason"),
    ("app.security.permissions", "Department"),
    ("app.security.permissions", "Permission"),
)


def checkpoint_serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


class BoundedInMemorySaver(InMemorySaver):
    """In-memory checkpointer that drops the least recently used conversations.

    Without a bound, every new conversation ID grows process memory until the replica dies.
    """

    def __init__(self, *, max_threads: int) -> None:
        super().__init__(serde=checkpoint_serializer())
        self._max_threads = max_threads
        self._recent: OrderedDict[str, None] = OrderedDict()
        self._lock = threading.Lock()

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: Any,
    ) -> RunnableConfig:
        result = super().put(config, checkpoint, metadata, new_versions)
        self._touch(config, create=True)
        return result

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        self._touch(config, create=False)
        return super().get_tuple(config)

    def _touch(self, config: RunnableConfig, *, create: bool) -> None:
        thread_id = str(config.get("configurable", {}).get("thread_id", ""))
        if not thread_id:
            return
        evict: list[str] = []
        with self._lock:
            if thread_id in self._recent:
                self._recent.move_to_end(thread_id)
            elif create:
                self._recent[thread_id] = None
            while len(self._recent) > self._max_threads:
                evict.append(self._recent.popitem(last=False)[0])
        for old in evict:
            self.delete_thread(old)

    @property
    def thread_count(self) -> int:
        return len(self._recent)


@asynccontextmanager
async def postgres_persistence(
    conninfo: str, *, max_connections: int = 10
) -> AsyncIterator[tuple[AsyncPostgresSaver, AsyncPostgresStore]]:
    """Checkpointer and store sharing a connection pool that survives dropped connections."""
    async with AsyncConnectionPool(
        conninfo,
        max_size=max_connections,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        check=AsyncConnectionPool.check_connection,
    ) as pool:
        saver = AsyncPostgresSaver(pool, serde=checkpoint_serializer())  # type: ignore[arg-type]
        store = AsyncPostgresStore(pool)  # type: ignore[arg-type]
        await saver.setup()
        await store.setup()
        yield saver, store
