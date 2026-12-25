"""Azure AI Content Safety Prompt Shields client.

Prompt Shields detects attacks in two kinds of untrusted text: the user's prompt (jailbreaks,
attempts to override the system rules) and third-party documents (instructions injected into
retrieved content). The system prompt is never sent: it is trusted and would cause false
positives.

Limits of the API (2024-09-01): user prompt up to 10,000 characters; up to five documents with
10,000 characters in total per request. Longer input is split into several requests; a document
counts as an attack when any of its parts does.
"""

import asyncio
import logging
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx
from azure.core.credentials_async import AsyncTokenCredential
from azure.core.exceptions import AzureError
from azure.identity.aio import DefaultAzureCredential

from app.config import ContentSafetySettings

logger = logging.getLogger(__name__)

MAX_PROMPT_CHARS = 10_000
MAX_DOCUMENT_CHARS = 10_000
MAX_DOCUMENTS = 5
_SCOPE = "https://cognitiveservices.azure.com/.default"
_RETRY_STATUS = frozenset({408, 429, 500, 502, 503, 504})


class ContentSafetyError(RuntimeError):
    """Prompt Shields could not give a verdict (configuration, network or service error)."""


@dataclass(frozen=True)
class ShieldResult:
    user_attack: bool = False
    # One flag per submitted document, in the order given.
    document_attacks: tuple[bool, ...] = ()

    @property
    def attacked_documents(self) -> list[int]:
        return [i for i, attack in enumerate(self.document_attacks) if attack]


def plan_batches(documents: Sequence[str]) -> list[list[tuple[int, str]]]:
    """Splits documents into requests of at most 5 parts and 10,000 characters in total.

    Returns (document index, text part) per request; a long document is split into parts.
    """
    parts = [
        (index, text[start : start + MAX_DOCUMENT_CHARS])
        for index, text in enumerate(documents)
        if text.strip()
        for start in range(0, len(text), MAX_DOCUMENT_CHARS)
    ]
    batches: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    size = 0
    for index, text in parts:
        if current and (len(current) == MAX_DOCUMENTS or size + len(text) > MAX_DOCUMENT_CHARS):
            batches.append(current)
            current, size = [], 0
        current.append((index, text))
        size += len(text)
    if current:
        batches.append(current)
    return batches


class PromptShield:
    def __init__(
        self,
        settings: ContentSafetySettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        credential: AsyncTokenCredential | None = None,
    ) -> None:
        if settings.endpoint is None:
            raise ContentSafetyError("Content Safety is not configured (EDI_CONTENT_SAFETY__*)")
        self._settings = settings
        self._url = (
            f"{str(settings.endpoint).rstrip('/')}/contentsafety/text:shieldPrompt"
            f"?api-version={settings.api_version}"
        )
        self._client = httpx.AsyncClient(timeout=settings.timeout_seconds, transport=transport)
        self._owned_credential: DefaultAzureCredential | None = None
        self._credential: AsyncTokenCredential | None = None
        if settings.api_key is None:
            if credential is None:
                self._owned_credential = DefaultAzureCredential()
                credential = self._owned_credential
            self._credential = credential
        self._limit = asyncio.Semaphore(settings.max_concurrency)

    @property
    def fail_closed(self) -> bool:
        return self._settings.fail_closed

    async def aclose(self) -> None:
        await self._client.aclose()
        if self._owned_credential is not None:
            await self._owned_credential.close()

    async def shield(self, user_prompt: str | None, documents: Sequence[str] = ()) -> ShieldResult:
        """Analyzes the user prompt and/or documents; raises ContentSafetyError without verdict."""
        batches = plan_batches(documents)
        prompt = user_prompt or ""
        # Long prompts are screened in parts; the first part travels with the first batch.
        parts = [
            prompt[start : start + MAX_PROMPT_CHARS]
            for start in range(0, len(prompt), MAX_PROMPT_CHARS)
            if prompt.strip()
        ]
        requests: list[tuple[str, list[tuple[int, str]]]] = []
        for part in parts:
            requests.append((part, batches.pop(0) if batches else []))
        requests.extend(("", batch) for batch in batches)
        if not requests:
            return ShieldResult(document_attacks=tuple(False for _ in documents))
        responses = await asyncio.gather(
            *(self._analyze(text, [part for _, part in batch]) for text, batch in requests)
        )
        user_attack = False
        attacks = [False] * len(documents)
        for (text, batch), (prompt_attack, flags) in zip(requests, responses, strict=True):
            user_attack = user_attack or (bool(text) and prompt_attack)
            for (index, _), flag in zip(batch, flags, strict=True):
                attacks[index] = attacks[index] or flag
        return ShieldResult(user_attack=user_attack, document_attacks=tuple(attacks))

    async def _analyze(self, prompt: str, documents: list[str]) -> tuple[bool, list[bool]]:
        body: dict[str, Any] = {"userPrompt": prompt, "documents": documents}
        data = await self._post(body)
        try:
            prompt_attack = bool((data.get("userPromptAnalysis") or {}).get("attackDetected"))
            flags = [bool(d["attackDetected"]) for d in data.get("documentsAnalysis") or []]
        except (AttributeError, KeyError, TypeError) as exc:
            raise ContentSafetyError("unexpected Prompt Shields response") from exc
        if len(flags) != len(documents):
            raise ContentSafetyError("Prompt Shields did not return one verdict per document")
        return prompt_attack, flags

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        attempts = self._settings.max_retries + 1
        for attempt in range(attempts):
            last = attempt + 1 == attempts
            try:
                headers = await self._headers()
            except (AzureError, ValueError) as exc:  # managed identity token
                raise ContentSafetyError(
                    f"no Content Safety credential ({type(exc).__name__})"
                ) from exc
            try:
                async with self._limit:
                    response = await self._client.post(self._url, json=body, headers=headers)
            except httpx.HTTPError as exc:
                if not last:
                    await asyncio.sleep(_backoff(attempt, None))
                    continue
                raise ContentSafetyError(
                    f"Prompt Shields unreachable ({type(exc).__name__})"
                ) from exc
            if response.status_code in _RETRY_STATUS and not last:
                await asyncio.sleep(_backoff(attempt, response.headers.get("Retry-After")))
                continue
            if response.status_code != 200:
                # Error bodies may echo the input text; only the status is reported.
                raise ContentSafetyError(f"Prompt Shields returned HTTP {response.status_code}")
            try:
                payload = response.json()
            except ValueError as exc:  # e.g. an HTML page from a proxy
                raise ContentSafetyError("unexpected Prompt Shields response") from exc
            if not isinstance(payload, dict):
                raise ContentSafetyError("unexpected Prompt Shields response")
            return payload
        raise ContentSafetyError("Prompt Shields retries exhausted")  # pragma: no cover

    async def _headers(self) -> dict[str, str]:
        if self._settings.api_key is not None:
            return {"Ocp-Apim-Subscription-Key": self._settings.api_key.get_secret_value()}
        if self._credential is None:  # pragma: no cover - set in __init__
            raise ContentSafetyError("no Content Safety credential")
        token = await self._credential.get_token(_SCOPE)
        return {"Authorization": f"Bearer {token.token}"}


def _backoff(attempt: int, retry_after: str | None) -> float:
    if retry_after is not None:
        try:
            return min(float(retry_after), 5.0)
        except ValueError:
            pass
    return min(0.5 * 2.0**attempt, 4.0) + random.uniform(0, 0.25)  # noqa: S311 - jitter only
