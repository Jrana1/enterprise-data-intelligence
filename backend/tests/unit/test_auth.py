import time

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
