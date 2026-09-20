"""ES256 / JWKS verification path in verify_jwt, fully offline (no network)."""
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app.core.config import settings
from app.core.exceptions import AppException
from app.core.security import verify_jwt

ISSUER = f"{settings.supabase_url}/auth/v1"


def _new_keypair():
    private_key = ec.generate_private_key(ec.SECP256R1())
    return private_key, private_key.public_key()


def _jwk_for(public_key, kid: str) -> dict:
    jwk = pyjwt.algorithms.ECAlgorithm.to_jwk(public_key, as_dict=True)
    jwk["kid"] = kid
    jwk["use"] = "sig"
    jwk["alg"] = "ES256"
    return jwk


def _mint(private_key, kid: str, payload: dict, alg: str = "ES256") -> str:
    return pyjwt.encode(payload, private_key, algorithm=alg, headers={"kid": kid})


class _StubJWKClient:
    """Stands in for jwt.PyJWKClient: resolves a token's kid to a fixed key."""

    def __init__(self, jwk: dict):
        self._signing_key = pyjwt.PyJWK.from_dict(jwk)

    def get_signing_key_from_jwt(self, token):
        return self._signing_key


@pytest.fixture
def signing_setup(monkeypatch):
    private_key, public_key = _new_keypair()
    kid = "test-kid-1"
    jwk = _jwk_for(public_key, kid)
    stub = _StubJWKClient(jwk)
    monkeypatch.setattr("app.core.security._get_jwks_client", lambda: stub)
    return private_key, kid


def test_verify_jwt_valid_es256(signing_setup):
    private_key, kid = signing_setup
    token = _mint(private_key, kid, {"sub": "user-es256", "iss": ISSUER})
    payload = verify_jwt(token)
    assert payload["sub"] == "user-es256"


def test_verify_jwt_es256_wrong_issuer(signing_setup):
    private_key, kid = signing_setup
    token = _mint(private_key, kid, {"sub": "user-es256", "iss": "https://not-our-project.supabase.co/auth/v1"})
    with pytest.raises(AppException) as exc_info:
        verify_jwt(token)
    assert exc_info.value.status_code == 401


def test_verify_jwt_es256_wrong_signing_key(monkeypatch):
    # Token signed by a *different* P-256 key than the one the JWKS client resolves.
    real_private_key, real_public_key = _new_keypair()
    other_private_key, _ = _new_keypair()
    kid = "test-kid-2"
    jwk = _jwk_for(real_public_key, kid)
    stub = _StubJWKClient(jwk)
    monkeypatch.setattr("app.core.security._get_jwks_client", lambda: stub)

    token = _mint(other_private_key, kid, {"sub": "user-es256", "iss": ISSUER})
    with pytest.raises(AppException) as exc_info:
        verify_jwt(token)
    assert exc_info.value.status_code == 401


def test_verify_jwt_rejects_alg_none():
    # Header claims alg "none" with no signature — must never be accepted.
    header = pyjwt.utils.base64url_encode(b'{"alg":"none","typ":"JWT"}').decode()
    body = pyjwt.utils.base64url_encode(b'{"sub":"user-es256"}').decode()
    token = f"{header}.{body}."
    with pytest.raises(AppException) as exc_info:
        verify_jwt(token)
    assert exc_info.value.status_code == 401


def test_verify_jwt_hs256_still_works():
    token = pyjwt.encode({"sub": "user-hs256"}, settings.supabase_jwt_secret, algorithm="HS256")
    payload = verify_jwt(token)
    assert payload["sub"] == "user-hs256"


def test_verify_jwt_hs256_without_secret_rejected(monkeypatch):
    monkeypatch.setattr(settings, "supabase_jwt_secret", None)
    token = pyjwt.encode({"sub": "user-hs256"}, "some-secret-that-wont-be-checked", algorithm="HS256")
    with pytest.raises(AppException) as exc_info:
        verify_jwt(token)
    assert exc_info.value.status_code == 401


def test_verify_jwt_jwks_client_error_rejected(monkeypatch):
    # get_signing_key_from_jwt can raise PyJWKClientError (e.g. JWKS fetch
    # failure, unknown kid) — this must surface as a generic 401, not a 500.
    private_key, _ = _new_keypair()
    kid = "test-kid-missing"

    class _FailingJWKClient:
        def get_signing_key_from_jwt(self, token):
            raise pyjwt.exceptions.PyJWKClientError("no key")

    monkeypatch.setattr("app.core.security._get_jwks_client", lambda: _FailingJWKClient())

    token = _mint(private_key, kid, {"sub": "user-es256", "iss": ISSUER})
    with pytest.raises(AppException) as exc_info:
        verify_jwt(token)
    assert exc_info.value.status_code == 401
