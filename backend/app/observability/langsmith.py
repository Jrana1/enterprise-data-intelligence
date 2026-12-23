"""LangSmith tracing for the assistant graph.

The tracer is attached per run through the graph config, so nothing else in the process is traced
and no global LANGSMITH_* environment variables are needed. In ``metadata`` mode inputs and
outputs are hidden before upload; ``full`` (local/test only, enforced by Settings) sends prompts,
retrieved documents, answers and model reasoning.
"""

import logging
from typing import Any

from langchain_core.tracers.langchain import LangChainTracer, wait_for_all_tracers
from langsmith import Client

from app.config import LangSmithContent, LangSmithSettings

logger = logging.getLogger(__name__)


def _hide(_: dict[str, Any]) -> dict[str, Any]:
    return {}


class LangSmithTracing:
    def __init__(self, settings: LangSmithSettings) -> None:
        if settings.api_key is None:
            raise ValueError("LangSmith API key missing")
        hide = settings.content is LangSmithContent.METADATA
        self._client = Client(
            api_url=str(settings.endpoint).rstrip("/") if settings.endpoint else None,
            api_key=settings.api_key.get_secret_value(),
            hide_inputs=_hide if hide else None,
            hide_outputs=_hide if hide else None,
        )
        self._project = settings.project
        self.content = settings.content

    @property
    def client(self) -> Client:
        """The configured client (honours ``content``); used for evaluation experiments."""
        return self._client

    def tracer(self, metadata: dict[str, str]) -> LangChainTracer:
        return LangChainTracer(
            project_name=self._project,
            client=self._client,
            tags=["edi-assistant", f"content:{self.content.value}"],
            metadata=metadata,
        )

    def flush(self) -> None:
        try:
            wait_for_all_tracers()
            self._client.flush()
        except Exception as exc:  # tracing must never break shutdown
            logger.warning("LangSmith flush failed", extra={"error": type(exc).__name__})


def build_tracing(settings: LangSmithSettings) -> LangSmithTracing | None:
    if not settings.is_configured:
        return None
    logger.info(
        "LangSmith tracing enabled",
        extra={"project": settings.project, "content": settings.content.value},
    )
    return LangSmithTracing(settings)
