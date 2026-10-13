"""p2s: every protected route refuses missing/bad tokens; revoked device keys are refused."""
import time
from unittest.mock import MagicMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


# Operations that declare the bearer scheme in OpenAPI are the ones behind a login.
PROTECTED = [
    (m.upper(), path)
    for path, ops in client.get("/openapi.json").json()["paths"].items()
    for m, op in ops.items()
    if op.get("security")
]


def _call(method, path, token=None):
    path = path.replace("{episode_id}", "11111111-1111-4111-8111-111111111111").replace("{meal_id}", "x")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.request(method, path, headers=headers)


def test_protected_routes_were_found():
    assert len(PROTECTED) >= 10


@pytest.mark.parametrize("method,path", PROTECTED)
def test_no_token_is_401(method, path):
    assert _call(method, path).status_code == 401


def _ec_token(claims, key):
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k"})


@pytest.fixture
def ec_key():
    key = ec.generate_private_key(ec.SECP256R1())
    jwks = MagicMock()
    jwks.get_signing_key_from_jwt.return_value.key = key.public_key()
    with patch("app.core.security._get_jwks_client", return_value=jwks):
        yield key


def _bad_tokens(ec_key):
    now = int(time.time())
    iss = f"{settings.supabase_url}/auth/v1"
    return {
        "garbage": "not.a.jwt",
        "expired_hs256": jwt.encode({"sub": "u", "exp": now - 60}, settings.supabase_jwt_secret, algorithm="HS256"),
        "wrong_secret": jwt.encode({"sub": "u"}, "x" * 40, algorithm="HS256"),
        "alg_none": jwt.encode({"sub": "u"}, None, algorithm="none"),
        "expired_es256": _ec_token({"sub": "u", "iss": iss, "exp": now - 60}, ec_key),
        "wrong_key_es256": _ec_token({"sub": "u", "iss": iss}, ec.generate_private_key(ec.SECP256R1())),
        "wrong_issuer_es256": _ec_token({"sub": "u", "iss": "https://evil.example/auth/v1"}, ec_key),
    }


@pytest.mark.parametrize("method,path", PROTECTED)
def test_bad_tokens_are_401(ec_key, monkeypatch, method, path):
    monkeypatch.setattr(settings, "supabase_jwt_issuer_check", True)
    # upload auth falls back to a device-key lookup: an empty key table
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    monkeypatch.setattr("app.core.security.get_supabase_client", lambda: sb)
    for name, token in _bad_tokens(ec_key).items():
        assert _call(method, path, token).status_code == 401, name


def test_revoked_or_unknown_device_key_is_401():
    sb = MagicMock()
    # revocation is the is_active filter: a revoked key's row is never returned
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    with patch("app.core.security.get_supabase_client", return_value=sb):
        response = client.post("/api/v1/uploads", headers={"Authorization": "Bearer revoked-key"},
                               files={"photo": ("a.jpg", b"x", "image/jpeg")})
    assert response.status_code == 401
    sb.table.return_value.select.return_value.eq.assert_called_once_with("is_active", True)


def test_cors_allows_only_listed_origins():
    def preflight(origin):
        return client.options(
            "/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
        ).headers.get("access-control-allow-origin")

    assert preflight("http://localhost:3000") == "http://localhost:3000"
    assert preflight("https://evil.example") is None


def test_profile_update_refuses_out_of_range_body_stats():
    from tests.test_routers_episodes import _auth

    for body in ({"weight_kg": 0}, {"height_cm": 0}, {"age": 5}, {"weight_kg": 900}):
        assert client.patch("/api/v1/profiles/me", json=body, headers=_auth()).status_code == 422, body
