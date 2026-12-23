import os
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.config import AuthSettings, Settings
from app.main import create_app
from app.security.auth import TokenVerifier

ISSUER = "http://idp.test/realms/edi"
AUDIENCE = "edi-api"

# Tests marked `langsmith` are only logged to LangSmith when a key is set explicitly
# (scripts/run-langsmith-tests.ps1); everywhere else, including CI, tracking stays off.
if not os.environ.get("LANGSMITH_API_KEY"):
    os.environ.setdefault("LANGSMITH_TEST_TRACKING", "false")


class StaticJwks:
    """Stands in for PyJWKClient so tests never touch the network."""

    def __init__(self, public_key: Any) -> None:
        self._key = public_key

    def get_signing_key_from_jwt(self, token: str) -> SimpleNamespace:
        return SimpleNamespace(key=self._key)


@pytest.fixture(scope="session")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def auth_settings() -> AuthSettings:
    return AuthSettings(issuer_url=ISSUER, audience=AUDIENCE)


@pytest.fixture
def verifier(auth_settings: AuthSettings, signing_key: rsa.RSAPrivateKey) -> TokenVerifier:
    return TokenVerifier(auth_settings, jwks_client=StaticJwks(signing_key.public_key()))  # type: ignore[arg-type]


@pytest.fixture
def make_token(signing_key: rsa.RSAPrivateKey) -> Callable[..., str]:
    def _make(
        roles: list[str] | None = None,
        *,
        key: Any = None,
        algorithm: str = "RS256",
        **overrides: Any,
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": "user-123",
            "preferred_username": "alice",
            "iat": now,
            "exp": now + 300,
            "realm_access": {"roles": roles or []},
        }
        claims.update(overrides)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, key or signing_key, algorithm=algorithm)

    return _make


@pytest.fixture
def settings(auth_settings: AuthSettings) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        auth=auth_settings,
        router_model={"provider": "typesafe", "model": "jev-test", "api_key": "router-secret"},
        sql_model={"provider": "mistral", "model": "sql-test", "api_key": "sql-secret"},
    )


@pytest.fixture
def client(settings: Settings, verifier: TokenVerifier) -> TestClient:
    return TestClient(create_app(settings, verifier), raise_server_exceptions=False)
