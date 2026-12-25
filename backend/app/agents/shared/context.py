"""Runtime context injected into every graph node (never checkpointed).

Holds the authenticated principal and service handles. Keeping these out of the graph state means
credentials and clients are never persisted, and the principal cannot be altered by node output.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from langchain_core.language_models.chat_models import BaseChatModel

from app.agents.routing.contracts import Router
from app.config import AssistantSettings
from app.guardrails.content_safety import ShieldResult
from app.guardrails.pii import PiiPolicy
from app.rag.models import RetrievedChunk
from app.security.permissions import Department, Principal
from app.text_to_sql.toolbox import SqlToolbox


class Retriever(Protocol):
    async def retrieve(
        self,
        query: str,
        department: Department,
        principal: Principal,
        *,
        since_year: int | None = None,
    ) -> Sequence[RetrievedChunk]: ...


@dataclass(frozen=True)
class SqlServices:
    """Text-to-SQL agents: user-aware tools and the SQL model (None = SQL agents disabled)."""

    toolbox: SqlToolbox
    model: BaseChatModel


class Shield(Protocol):
    """Prompt Shields (app.guardrails.content_safety.PromptShield)."""

    @property
    def fail_closed(self) -> bool: ...

    async def shield(
        self, user_prompt: str | None, documents: Sequence[str] = ()
    ) -> ShieldResult: ...


@dataclass(frozen=True)
class GuardrailServices:
    """Input and output guardrails; the default checks nothing (tests, no configuration)."""

    input_pii: PiiPolicy = field(default_factory=lambda: PiiPolicy({}))
    # None = Prompt Shields not configured.
    shield: Shield | None = None
    shield_questions: bool = True
    shield_documents: bool = True
    output_pii: PiiPolicy = field(default_factory=lambda: PiiPolicy({}))
    # None = no groundedness check (EDI_GUARD_MODEL__* not configured or disabled).
    guard_model: BaseChatModel | None = None
    groundedness_action: Literal["annotate", "withhold"] = "annotate"
    groundedness_max_source_chars: int = 40_000


@dataclass(frozen=True)
class AgentServices:
    router: Router
    retriever: Retriever
    rag_model: BaseChatModel
    answer_model: BaseChatModel
    settings: AssistantSettings
    sql: SqlServices | None = None
    guardrails: GuardrailServices = field(default_factory=GuardrailServices)


@dataclass(frozen=True)
class AgentContext:
    principal: Principal
    services: AgentServices
    request_id: str | None = None
    # Full text of cited passages by citation ref, for the groundedness check of this run.
    # Lives only in the run's context, never in the checkpointed graph state.
    evidence: dict[str, str] = field(default_factory=dict)
