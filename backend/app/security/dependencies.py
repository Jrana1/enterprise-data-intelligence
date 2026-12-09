"""FastAPI dependencies for authentication and authorization."""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.security.auth import AuthenticationError, AuthNotConfiguredError, TokenVerifier
from app.security.permissions import Permission, Principal

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)


def get_token_verifier(request: Request) -> TokenVerifier:
    verifier: TokenVerifier = request.app.state.token_verifier
    return verifier


async def get_current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    verifier: Annotated[TokenVerifier, Depends(get_token_verifier)],
) -> Principal:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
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
