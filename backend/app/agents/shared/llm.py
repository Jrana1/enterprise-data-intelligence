"""Chat model construction for specialist roles (Mistral via LangChain)."""

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_mistralai import ChatMistralAI

from app.config import GenerativeModelSettings

SUPPORTED_PROVIDERS = frozenset({"mistral"})


class ModelNotConfiguredError(RuntimeError):
    """A model role is required but has no provider/model/key configured."""


def build_chat_model(settings: GenerativeModelSettings, role: str) -> BaseChatModel:
    if not settings.is_configured or settings.api_key is None:
        raise ModelNotConfiguredError(
            f"The {role} model is not configured (EDI_{role.upper()}_MODEL__PROVIDER/MODEL/API_KEY)"
        )
    if settings.provider not in SUPPORTED_PROVIDERS:
        raise ModelNotConfiguredError(f"Unsupported {role} model provider {settings.provider!r}")
    kwargs: dict[str, object] = {}
    if settings.base_url is not None:
        kwargs["endpoint"] = str(settings.base_url)
    if settings.max_tokens is not None:
        kwargs["max_tokens"] = settings.max_tokens
    return ChatMistralAI(
        model_name=settings.model or "",
        mistral_api_key=settings.api_key,
        temperature=settings.temperature,
        max_retries=settings.max_retries,
        timeout=int(settings.timeout_seconds),
        **kwargs,
    )


def model_label(settings: GenerativeModelSettings) -> str:
    return f"{settings.provider}/{settings.model}"
