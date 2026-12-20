import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import AuthSettings
from app.security.auth import AuthenticationError, AuthNotConfiguredError, TokenVerifier
from app.security.permissions import Permission


def test_valid_token_maps_roles(verifier, make_token):
    principal = verifier.verify(make_token(["sales_analyst", "unknown_role"]))
    assert principal.subject == "user-123"
    assert principal.roles == frozenset({"sales_analyst", "unknown_role"})
    assert principal.permissions == frozenset({Permission.SALES_READ})


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "http://evil.test/realms/edi"},
        {"aud": "another-api"},
        {"exp": int(time.time()) - 3600},
        {"sub": None},
    ],
    ids=["wrong-issuer", "wrong-audience", "expired", "missing-sub"],
)
def test_rejects_invalid_claims(verifier, make_token, overrides):
    with pytest.raises(AuthenticationError):
        verifier.verify(make_token(["sales_analyst"], **overrides))


def test_rejects_token_signed_by_other_key(verifier, make_token):
    attacker = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(AuthenticationError):
        verifier.verify(make_token(["executive"], key=attacker))


def test_rejects_hmac_token_using_public_key_confusion(verifier, make_token):
    with pytest.raises(AuthenticationError):
        verifier.verify(
            make_token(
                ["executive"], key="shared-secret-at-least-32-bytes-long!", algorithm="HS256"
            )
        )


def test_non_list_roles_claim_grants_nothing(verifier, make_token):
    principal = verifier.verify(make_token(realm_access={"roles": "executive"}))
    assert principal.permissions == frozenset()


def test_unconfigured_provider_fails_closed(make_token):
    with pytest.raises(AuthNotConfiguredError):
        TokenVerifier(AuthSettings()).verify(make_token(["executive"]))


def test_symmetric_algorithms_cannot_be_configured():
    with pytest.raises(ValueError, match="asymmetric"):
        AuthSettings(algorithms=["HS256"])


ENTRA_ISSUER = "https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/v2.0"
ENTRA_API_CLIENT_ID = "66666666-7777-8888-9999-000000000000"


@pytest.fixture
def entra_verifier(signing_key):
    from tests.conftest import StaticJwks

    settings = AuthSettings(
        issuer_url=ENTRA_ISSUER,
        jwks_url=ENTRA_ISSUER.replace("/v2.0", "/discovery/v2.0/keys"),
        audience=ENTRA_API_CLIENT_ID,
        roles_claim="roles",
    )
    return TokenVerifier(settings, jwks_client=StaticJwks(signing_key.public_key()))  # type: ignore[arg-type]


def entra_token(signing_key, **overrides):
    """Shape of a Microsoft Entra ID v2.0 access token: app roles in the top-level `roles` claim."""
    now = int(time.time())
    claims = {
        "iss": ENTRA_ISSUER,
        "aud": ENTRA_API_CLIENT_ID,
        "sub": "entra-subject",
        "preferred_username": "admin@contoso.example",
        "iat": now,
        "exp": now + 300,
        "roles": ["executive", "hr_manager"],
        **overrides,
    }
    return jwt.encode(claims, signing_key, algorithm="RS256")


def test_entra_v2_access_token_maps_app_roles(entra_verifier, signing_key):
    principal = entra_verifier.verify(entra_token(signing_key))
    assert principal.username == "admin@contoso.example"
    assert Permission.HR_SENSITIVE_READ in principal.permissions
    assert Permission.CROSS_DEPARTMENT in principal.permissions


@pytest.mark.parametrize(
    "overrides",
    [
        # v1 tokens (API not set to v2 access tokens) carry the sts.windows.net issuer.
        {"iss": "https://sts.windows.net/11111111-2222-3333-4444-555555555555/"},
        # Tokens issued for Microsoft Graph instead of the API (SPA without the API scope).
        {"aud": "00000003-0000-0000-c000-000000000000"},
    ],
    ids=["v1-issuer", "graph-audience"],
)
def test_entra_tokens_for_wrong_issuer_or_audience_are_rejected(
    entra_verifier, signing_key, overrides
):
    with pytest.raises(AuthenticationError):
        entra_verifier.verify(entra_token(signing_key, **overrides))
