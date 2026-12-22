"""One OpenTelemetry span per LangGraph node (edi.node=<name>).

Only structural attributes are recorded (node, department); never prompts, documents, PII or
model reasoning. ``functools.wraps`` keeps the signature so LangGraph still injects ``runtime``.
"""

import functools
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

from app.observability.telemetry import get_tracer

P = ParamSpec("P")
R = TypeVar("R")

_tracer = get_tracer("edi.orchestration")


def traced_node(name: str) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with _tracer.start_as_current_span(f"node {name}") as span:
                span.set_attribute("edi.node", name)
                department = _department(args[0] if args else None)
                if department:
                    span.set_attribute("edi.department", department)
                return await func(*args, **kwargs)

        return wrapper

    return decorator


def _department(state: Any) -> str | None:
    if isinstance(state, dict):
        value = state.get("department")
        return str(value) if value is not None else None
    return None
