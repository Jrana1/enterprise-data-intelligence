"""Agentic RAG assistant endpoints.

Responses stream as Server-Sent Events (``text/event-stream``) by default:
``progress`` (routing, retrieval, department status), ``token`` (synthesised answer text),
``clarification`` (the run is paused; answer via the clarification endpoint), ``answer``
(final answer with citations) and ``error``. ``?stream=false`` returns the final event as JSON.
Conversations are scoped to the authenticated user by the service.
"""

import json
import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.api.middleware import CodedHTTPException
from app.api.rate_limit import Lease, RateLimitExceededError, UserRateLimiter
from app.config import Settings
from app.guardrails.budget import BudgetExceededError
from app.observability.logging import request_id_var
from app.orchestration.graph import ClarificationResponse
from app.orchestration.service import AssistantEvent, AssistantService, NoPendingClarificationError
from app.security.dependencies import require_any_permission
from app.security.permissions import Department, Permission, Principal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])

AssistantUser = Annotated[
    Principal,
    Depends(
        require_any_permission(
            Permission.SALES_READ, Permission.HR_READ, Permission.PURCHASING_READ
        )
    ),
]
ConversationId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{8,64}$")]
Stream = Annotated[bool, Query(description="Server-Sent Events (true) or one JSON body")]


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=20_000)
    dashboard_department: Department | None = None


def get_assistant(request: Request) -> AssistantService:
    assistant: AssistantService | None = request.app.state.assistant
    if assistant is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Assistant is unavailable"
        )
    return assistant


Assistant = Annotated[AssistantService, Depends(get_assistant)]


def _check_budget(assistant: AssistantService, principal: Principal) -> None:
    try:
        assistant.check_budget(principal)
    except BudgetExceededError as exc:
        raise CodedHTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="budget_exceeded",
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds or 60)},
        ) from exc


def _acquire(request: Request, principal: Principal) -> Lease:
    limiter: UserRateLimiter = request.app.state.assistant_limiter
    try:
        return limiter.acquire(principal.subject)
    except RateLimitExceededError as exc:
        logger.info("Assistant rate limit exceeded", extra={"subject": principal.subject})
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many assistant requests; try again shortly",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc


@router.post("/conversations/{conversation_id}/messages", response_model=None)
async def ask(
    request: Request,
    conversation_id: ConversationId,
    body: AskRequest,
    principal: AssistantUser,
    assistant: Assistant,
    stream: Stream = True,
) -> StreamingResponse | JSONResponse:
    settings: Settings = request.app.state.settings
    question = body.question.strip()
    if not question or len(question) > settings.assistant.max_question_chars:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Question must be 1-{settings.assistant.max_question_chars} characters",
        )
    _check_budget(assistant, principal)
    lease = _acquire(request, principal)
    events = assistant.ask(
        principal,
        conversation_id,
        question,
        dashboard_department=body.dashboard_department,
        request_id=request_id_var.get(),
    )
    return await _respond(_holding(lease, events), stream)


@router.post("/conversations/{conversation_id}/clarification", response_model=None)
async def clarify(
    request: Request,
    conversation_id: ConversationId,
    body: ClarificationResponse,
    principal: AssistantUser,
    assistant: Assistant,
    stream: Stream = True,
) -> StreamingResponse | JSONResponse:
    _check_budget(assistant, principal)
    lease = _acquire(request, principal)
    events = assistant.resume(principal, conversation_id, body, request_id=request_id_var.get())
    # Pull the first event now so "nothing to resume" is a clean 409 instead of a broken stream.
    try:
        first = await anext(events)
    except NoPendingClarificationError as exc:
        lease.release()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This conversation is not waiting for a clarification",
        ) from exc
    except StopAsyncIteration:
        first = None
    except BaseException:
        lease.release()
        raise
    return await _respond(_holding(lease, _prepend(first, events)), stream)


@router.get("/usage")
async def usage(principal: AssistantUser, assistant: Assistant) -> dict[str, Any]:
    """The caller's token and cost usage today (UTC) and the configured limits."""
    return assistant.usage(principal) or {}


@router.get("/conversations/{conversation_id}")
async def conversation(
    conversation_id: ConversationId, principal: AssistantUser, assistant: Assistant
) -> dict[str, Any]:
    return await assistant.conversation(principal, conversation_id)


async def _holding(
    lease: Lease, events: AsyncIterator[AssistantEvent]
) -> AsyncIterator[AssistantEvent]:
    """Keeps the concurrency slot until the run ends or the client disconnects."""
    try:
        async for event in events:
            yield event
    finally:
        lease.release()


async def _prepend(
    first: AssistantEvent | None, rest: AsyncIterator[AssistantEvent]
) -> AsyncIterator[AssistantEvent]:
    if first is not None:
        yield first
    async for event in rest:
        yield event


async def _respond(
    events: AsyncIterator[AssistantEvent], stream: bool
) -> StreamingResponse | JSONResponse:
    request_id = request_id_var.get()
    if not stream:
        final: AssistantEvent | None = None
        async for event in events:
            if event["event"] in {"answer", "clarification"}:
                final = event
        if final is None:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail="The assistant gave no answer"
            )
        return JSONResponse({"event": final["event"], "data": final["data"]})
    return StreamingResponse(
        _sse(events, request_id),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


async def _sse(events: AsyncIterator[AssistantEvent], request_id: str | None) -> AsyncIterator[str]:
    try:
        async for event in events:
            yield _format(event["event"], event["data"])
    except Exception:
        # Headers are already sent; report a generic error event, never internals.
        logger.exception("Assistant stream failed", extra={"request_id": request_id})
        yield _format(
            "error",
            {
                "code": "assistant_error",
                "message": "The assistant could not complete this answer",
                "request_id": request_id,
            },
        )


def _format(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
