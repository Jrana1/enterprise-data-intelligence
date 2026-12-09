"""FastAPI application factory."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.middleware import install_exception_handlers, install_middleware
from app.api.routes import health, identity
from app.config import Settings, get_settings
from app.observability.logging import configure_logging
from app.observability.telemetry import configure_telemetry
from app.security.auth import TokenVerifier


def create_app(settings: Settings | None = None, verifier: TokenVerifier | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    is_local = settings.environment in {"local", "test"}
    app = FastAPI(
        title="Enterprise Data Intelligence API",
        version="0.1.0",
        docs_url="/docs" if is_local else None,
        redoc_url=None,
        openapi_url="/openapi.json" if is_local else None,
    )
    app.state.settings = settings
    app.state.token_verifier = verifier or TokenVerifier(settings.auth)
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

    configure_telemetry(app, settings.telemetry)
    return app
