"""One OpenTelemetry span per LangGraph node (edi.node=<name>).

Only structural attributes are recorded (node, department); never prompts, documents, PII or
model reasoning. ``functools.wraps`` keeps the signature so LangGraph still injects ``runtime``.
"""

import functools
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

from langgraph.errors import GraphBubbleUp
from opentelemetry.trace import Status, StatusCode

from app.observability.telemetry import get_tracer

P = ParamSpec("P")
R = TypeVar("R")

_tracer = get_tracer("edi.orchestration")


def traced_node(name: str) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            # Exceptions are recorded manually: interrupt() raises GraphBubbleUp as normal
            # control flow, which must not show up as a failed span.
            with _tracer.start_as_current_span(
                f"node {name}", record_exception=False, set_status_on_exception=False
            ) as span:
                span.set_attribute("edi.node", name)
                department = _department(args[0] if args else None)
                if department:
                    span.set_attribute("edi.department", department)
                try:
                    return await func(*args, **kwargs)
                except GraphBubbleUp:
                    span.set_attribute("edi.interrupted", True)
                    raise
                except Exception as exc:
                    span.record_exception(exc)
                    span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                    raise

        return wrapper

    return decorator


def _department(state: Any) -> str | None:
    if isinstance(state, dict):
        value = state.get("department")
        return str(value) if value is not None else None
    return None
