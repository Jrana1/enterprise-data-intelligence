"""OAuth2 / OpenID Connect bearer-token verification."""

from collections.abc import Mapping
from typing import Any

import jwt
from jwt import PyJWKClient

from app.config import AuthSettings
from app.security.permissions import Principal


class AuthenticationError(Exception):
    """Raised for any token problem. The message is safe to log, not to return verbatim."""


class AuthNotConfiguredError(AuthenticationError):
    pass


def _extract_claim(claims: Mapping[str, Any], dotted_path: str) -> Any:
    value: Any = claims
    for part in dotted_path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


class TokenVerifier:
    """Validates signature, issuer, audience, expiry and maps roles to a :class:`Principal`."""

    def __init__(self, settings: AuthSettings, jwks_client: PyJWKClient | None = None) -> None:
        self._settings = settings
        jwks_url = settings.resolved_jwks_url
        if jwks_client is not None:
            self._jwks_client: PyJWKClient | None = jwks_client
        elif jwks_url is not None:
            self._jwks_client = PyJWKClient(
                jwks_url, cache_keys=True, lifespan=max(settings.jwks_cache_seconds, 1)
            )
        else:
            self._jwks_client = None

    def verify(self, token: str) -> Principal:
        settings = self._settings
        if not settings.is_configured or self._jwks_client is None:
            raise AuthNotConfiguredError("Authentication provider is not configured")
        try:
            signing_key = self._jwks_client.get_signing_key_from_jwt(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                key=signing_key.key,
                algorithms=settings.algorithms,
                audience=settings.audience,
                issuer=str(settings.issuer_url).rstrip("/"),
                leeway=settings.leeway_seconds,
                options={"require": ["exp", "iat", "iss", "sub", "aud"]},
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
            raise AuthenticationError(f"Token rejected: {type(exc).__name__}") from exc

        raw_roles = _extract_claim(claims, settings.roles_claim)
        roles = (
            frozenset(r for r in raw_roles if isinstance(r, str))
            if isinstance(raw_roles, list)
            else frozenset()
        )
        return Principal(
            subject=str(claims["sub"]),
            username=claims.get("preferred_username"),
            email=claims.get("email"),
            roles=roles,
        )
