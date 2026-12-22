"""FastAPI application factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.middleware import install_exception_handlers, install_middleware
from app.api.rate_limit import UserRateLimiter
from app.api.routes import assistant, dashboards, health, identity
from app.config import Settings, get_settings
from app.database.executor import ReadOnlySqlExecutor, SqlExecutor
from app.observability.logging import configure_logging
from app.observability.telemetry import configure_telemetry
from app.orchestration.factory import assistant_lifespan
from app.orchestration.service import AssistantService
from app.security.auth import TokenVerifier

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        if app.state.assistant is None:
            app.state.assistant = await stack.enter_async_context(
                assistant_lifespan(app.state.settings)
            )
        yield
    executor = app.state.sql_executor
    if isinstance(executor, ReadOnlySqlExecutor):
        executor.dispose()


def create_app(
    settings: Settings | None = None,
    verifier: TokenVerifier | None = None,
    sql_executor: SqlExecutor | None = None,
    assistant_service: AssistantService | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    if settings.auth.dev_user_roles:
        logger.warning(
            "Local development authentication bypass is ENABLED for loopback requests",
            extra={"dev_roles": sorted(settings.auth.dev_user_roles)},
        )

    is_local = settings.environment in {"local", "test"}
    app = FastAPI(
        title="Enterprise Data Intelligence API",
        version="0.1.0",
        docs_url="/docs" if is_local else None,
        redoc_url=None,
        openapi_url="/openapi.json" if is_local else None,
        lifespan=_lifespan,
    )
    app.state.settings = settings
    app.state.token_verifier = verifier or TokenVerifier(settings.auth)
    app.state.sql_executor = sql_executor or ReadOnlySqlExecutor(settings.database)
    # Injected in tests; otherwise built from settings in the lifespan (None if not configured).
    app.state.assistant = assistant_service
    app.state.assistant_limiter = UserRateLimiter(
        requests_per_minute=settings.assistant.requests_per_minute,
        max_concurrent=settings.assistant.max_concurrent_requests,
    )
    app.dependency_overrides[get_settings] = lambda: settings

    install_middleware(app)
    install_exception_handlers(app)
    # Added last so it is the outermost middleware and also decorates error responses.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )

    app.include_router(health.router)
    app.include_router(identity.router)
    app.include_router(dashboards.router)
    app.include_router(assistant.router)

    configure_telemetry(app, settings.telemetry)
    return app
