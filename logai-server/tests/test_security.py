import pytest
import jwt
from app.core.config import settings
from app.core.security import verify_jwt


def _make_jwt(payload: dict) -> str:
    return jwt.encode(payload, settings.supabase_jwt_secret, algorithm="HS256")


def test_verify_jwt_valid():
    token = _make_jwt({"sub": "user-123", "email": "test@example.com"})
    result = verify_jwt(token)
    assert result["sub"] == "user-123"


def test_verify_jwt_invalid():
    with pytest.raises(Exception):
        verify_jwt("invalid-token")


def test_verify_jwt_wrong_secret():
    token = jwt.encode({"sub": "user-123"}, "wrong-secret", algorithm="HS256")
    with pytest.raises(Exception):
        verify_jwt(token)


def test_openapi_declares_bearer_scheme():
    from fastapi.testclient import TestClient
    from app.main import app

    schemes = TestClient(app).get("/openapi.json").json()["components"]["securitySchemes"]
    assert any(v.get("scheme") == "bearer" for v in schemes.values())
