"""Runtime context injected into every graph node (never checkpointed).

Holds the authenticated principal and service handles. Keeping these out of the graph state means
credentials and clients are never persisted, and the principal cannot be altered by node output.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from langchain_core.language_models.chat_models import BaseChatModel

from app.agents.routing.contracts import Router
from app.config import AssistantSettings
from app.rag.models import RetrievedChunk
from app.security.permissions import Department, Principal
from app.text_to_sql.toolbox import SqlToolbox


class Retriever(Protocol):
    async def retrieve(
        self, query: str, department: Department, principal: Principal
    ) -> Sequence[RetrievedChunk]: ...


@dataclass(frozen=True)
class SqlServices:
    """Text-to-SQL agents: user-aware tools and the SQL model (None = SQL agents disabled)."""

    toolbox: SqlToolbox
    model: BaseChatModel


@dataclass(frozen=True)
class AgentServices:
    router: Router
    retriever: Retriever
    rag_model: BaseChatModel
    answer_model: BaseChatModel
    settings: AssistantSettings
    sql: SqlServices | None = None


@dataclass(frozen=True)
class AgentContext:
    principal: Principal
    services: AgentServices
    request_id: str | None = None
