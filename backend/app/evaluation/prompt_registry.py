"""Versioned copies of the assistant's prompts in the LangSmith prompt hub.

The application always uses the prompts from code: they are reviewed with the code and there is
no runtime dependency on LangSmith. Evaluation runs push the current texts (built by the same
functions the agents use); LangSmith creates a new commit only when a text changed, and every
experiment records the commit of each prompt it ran with.

Usage (from backend/):  python -m app.evaluation.prompt_registry
"""

import contextlib
import hashlib
import json
import logging
import sys

from langchain_core.prompts import ChatPromptTemplate
from langsmith import Client
from langsmith.utils import LangSmithConflictError

from app.agents.hr.agent import PROFILE as HR_PROFILE
from app.agents.purchasing.agent import PROFILE as PURCHASING_PROFILE
from app.agents.routing.jev import fallback_router_system, routing_questions
from app.agents.sales.agent import PROFILE as SALES_PROFILE
from app.agents.shared.prompts import (
    CONTEXTUALIZE_SYSTEM,
    SYNTHESIZE_SYSTEM,
    answer_system,
    grade_system,
    rewrite_system,
)
from app.agents.shared.sql_prompts import SQL_RULES, tool_definitions
from app.config import AssistantSettings, get_settings
from app.evaluation.langsmith_sync import git_commit
from app.guardrails.output import GROUNDEDNESS_SYSTEM
from app.observability.langsmith import build_tracing
from app.rag.retrieval.multi_query import VARIANTS_SYSTEM

logger = logging.getLogger(__name__)

DOCUMENTS = "{{task}}\n\nDocuments:\n{{documents}}"


def prompt_texts() -> dict[str, tuple[str, str]]:
    """Prompt name -> (system text, human message template), as sent by the application.

    Human templates use mustache placeholders for the runtime values; the Jev entry is the typed
    question set sent with every routing request (JSON, not a chat prompt).
    """
    prompts: dict[str, tuple[str, str]] = {
        "edi-router-jev": (json.dumps(routing_questions(), indent=2), "{{user_question}}"),
        "edi-router-fallback": (fallback_router_system(), "{{question}}"),
        "edi-contextualize": (
            CONTEXTUALIZE_SYSTEM,
            "Conversation:\n{{transcript}}\n\nLatest message: {{question}}",
        ),
        "edi-synthesize": (SYNTHESIZE_SYSTEM, "Specialist answers:\n{{sections}}"),
        # Static part of the Text-to-SQL prompt and its tools; the catalog, notes and examples
        # are added per caller at run time.
        "edi-sql-agent": (
            f"{SQL_RULES}\n\nTools:\n{json.dumps(tool_definitions(), indent=2)}",
            "{{task}}",
        ),
        # Output guardrail: groundedness check by the guard model.
        "edi-groundedness": (
            GROUNDEDNESS_SYSTEM,
            "Question: {{question}}\n\nSources:\n{{sources}}\n\nAnswer to check:\n{{answer}}",
        ),
    }
    # Variant count as rendered with the default EDI_ASSISTANT__MULTI_QUERY.
    variants = AssistantSettings().multi_query - 1
    for profile in (SALES_PROFILE, HR_PROFILE, PURCHASING_PROFILE):
        name = profile.department.value.lower()
        prompts[f"edi-{name}-grade"] = (grade_system(profile), DOCUMENTS)
        prompts[f"edi-{name}-rewrite"] = (
            rewrite_system(profile),
            "{{task}}\nQueries already tried:\n{{queries}}",
        )
        prompts[f"edi-{name}-answer"] = (answer_system(profile), DOCUMENTS)
        prompts[f"edi-{name}-query-variants"] = (
            VARIANTS_SYSTEM.format(department=profile.display_name, count=variants),
            "Question: {{question}}",
        )
    return prompts


def prompts_fingerprint() -> str:
    """Content hash of all prompts; recorded even when nothing is uploaded."""
    payload = json.dumps(prompt_texts(), sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def _template(system: str, human: str) -> ChatPromptTemplate:
    # Mustache: literal braces in the texts (e.g. the Jev JSON) need no escaping.
    return ChatPromptTemplate.from_messages(
        [("system", system), ("human", human)], template_format="mustache"
    )


def sync_prompts(client: Client, commit: str) -> dict[str, str]:
    """Pushes changed prompts; returns prompt name -> LangSmith commit hash (first 8 chars)."""
    versions: dict[str, str] = {}
    for name, (system, human) in prompt_texts().items():
        # A conflict means the text is unchanged since the latest commit.
        with contextlib.suppress(LangSmithConflictError):
            client.push_prompt(
                name,
                object=_template(system, human),
                description="EDI assistant prompt (source of truth: backend code)",
                tags=["edi", name.split("-")[1]],
                commit_description=f"git {commit}",
            )
        versions[name] = client.pull_prompt_commit(name).commit_hash[:8]
    return versions


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    tracing = build_tracing(get_settings().langsmith)
    if tracing is None:
        print("LangSmith is not configured (EDI_LANGSMITH__*)", file=sys.stderr)
        return 2
    for name, version in sync_prompts(tracing.client, git_commit()).items():
        print(f"{name:<24} {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
