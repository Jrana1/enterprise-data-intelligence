"""FastAPI dependencies for authentication and authorization."""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings
from app.security.auth import AuthenticationError, AuthNotConfiguredError, TokenVerifier
from app.security.permissions import Permission, Principal

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})
_LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})
_PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip")
DEV_PRINCIPAL_SUBJECT = "local-dev-user"


def get_token_verifier(request: Request) -> TokenVerifier:
    verifier: TokenVerifier = request.app.state.token_verifier
    return verifier


def _local_dev_principal(request: Request) -> Principal | None:
    """Principal for token-less local development, or None when the bypass does not apply.

    Requires EDI_ENVIRONMENT=local, configured dev roles, a loopback peer, a loopback Host header
    (defeats DNS rebinding) and no proxy headers (a same-host proxy or forwarder makes a remote
    caller look local).
    """
    settings: Settings = request.app.state.settings
    roles = settings.auth.dev_user_roles
    if settings.environment != "local" or not roles:
        return None
    client_host = request.client.host if request.client else None
    if client_host not in _LOOPBACK_HOSTS or request.url.hostname not in _LOOPBACK_HOSTNAMES:
        return None
    if any(header in request.headers for header in _PROXY_HEADERS):
        return None
    return Principal(
        subject=DEV_PRINCIPAL_SUBJECT, username="local.developer", roles=frozenset(roles)
    )


async def get_current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    verifier: Annotated[TokenVerifier, Depends(get_token_verifier)],
) -> Principal:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        dev_principal = _local_dev_principal(request)
        if dev_principal is not None:
            return dev_principal
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    try:
        # PyJWKClient performs blocking HTTP when its key cache is cold.
        return await run_in_threadpool(verifier.verify, credentials.credentials)
    except AuthNotConfiguredError as exc:
        logger.error("Authentication requested but no identity provider is configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is unavailable",
        ) from exc
    except AuthenticationError as exc:
        logger.info("Rejected bearer token: %s", exc)
        raise unauthorized from exc


CurrentPrincipal = Annotated[Principal, Depends(get_current_principal)]


def require_permissions(*required: Permission) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency factory: caller must hold *all* listed permissions."""

    async def _dependency(principal: CurrentPrincipal) -> Principal:
        missing = [p for p in required if not principal.has(p)]
        if missing:
            logger.warning(
                "Authorization denied",
                extra={"subject": principal.subject, "missing": [str(m) for m in missing]},
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        return principal

    return _dependency


def require_any_permission(*candidates: Permission) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency factory: caller must hold *at least one* listed permission."""

    async def _dependency(principal: CurrentPrincipal) -> Principal:
        if not any(principal.has(p) for p in candidates):
            logger.warning(
                "Authorization denied",
                extra={"subject": principal.subject, "required_any": [str(p) for p in candidates]},
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        return principal

    return _dependency
