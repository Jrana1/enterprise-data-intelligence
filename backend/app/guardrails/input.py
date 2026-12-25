"""Input guardrails: PII in questions and Prompt Shields for questions and retrieved passages.

Runs before anything else sees the question: the router, models, logs and the conversation
history only ever get the redacted text. A blocked question is never stored.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.agents.shared.context import GuardrailServices
from app.guardrails.content_safety import ContentSafetyError

logger = logging.getLogger(__name__)


class InputBlock(StrEnum):
    PERSONAL_DATA = "personal_data"
    PROMPT_ATTACK = "prompt_attack"
    SAFETY_UNAVAILABLE = "safety_unavailable"


@dataclass(frozen=True)
class QuestionCheck:
    text: str
    redacted: tuple[str, ...] = ()
    blocked: InputBlock | None = None
    blocked_types: tuple[str, ...] = ()


async def check_question(question: str, guards: GuardrailServices) -> QuestionCheck:
    pii = guards.input_pii.apply(question)
    if pii.blocked:
        # Not sent anywhere, not even to Prompt Shields.
        return QuestionCheck(text="", blocked=InputBlock.PERSONAL_DATA, blocked_types=pii.blocked)
    if guards.shield is not None and guards.shield_questions:
        try:
            result = await guards.shield.shield(pii.text)
        except ContentSafetyError as exc:
            logger.warning("Prompt Shields unavailable for a question", extra={"error": str(exc)})
            if guards.shield.fail_closed:
                return QuestionCheck(text="", blocked=InputBlock.SAFETY_UNAVAILABLE)
        else:
            if result.user_attack:
                logger.warning("Prompt Shields blocked a question")
                return QuestionCheck(text="", blocked=InputBlock.PROMPT_ATTACK)
    return QuestionCheck(text=pii.text, redacted=pii.found)


async def screen_documents(texts: Sequence[str], guards: GuardrailServices) -> list[bool]:
    """True per passage that contains an attack. Raises ContentSafetyError when failing closed."""
    if guards.shield is None or not guards.shield_documents or not texts:
        return [False] * len(texts)
    try:
        result = await guards.shield.shield(None, texts)
    except ContentSafetyError as exc:
        logger.warning("Prompt Shields unavailable for documents", extra={"error": str(exc)})
        if guards.shield.fail_closed:
            raise
        return [False] * len(texts)
    return list(result.document_attacks)
