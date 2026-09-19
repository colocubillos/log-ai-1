import logging

import pytest
from fastapi.testclient import TestClient
from jose import jwt
from pydantic import ValidationError

from app.core.config import settings
from app.core.exceptions import unhandled_exception_handler
from app.main import app
from app.models.schemas import ProfileUpdate

client = TestClient(app)


# Temporary route on the real app that blows up with a PII-looking message.
# The path is deliberately outside AUDITED_PREFIXES so the audit middleware
# does not try to reach Supabase.
@app.get("/__test/boom")
def _boom():
    raise RuntimeError("secret@example.com")


# Starlette's ServerErrorMiddleware re-raises after the handler has produced
# the 500 response so the ASGI server can log it; tell TestClient not to
# re-raise so we can inspect the response the client actually sees.
error_client = TestClient(app, raise_server_exceptions=False)


def _make_jwt(payload: dict) -> str:
    return jwt.encode(payload, settings.supabase_jwt_secret, algorithm="HS256")


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "2.0.0"}


def test_openapi_lists_all_nine_routes():
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]

    assert set(paths["/api/v1/uploads"].keys()) >= {"post"}
    assert set(paths["/api/v1/meals/today"].keys()) >= {"get"}
    assert set(paths["/api/v1/meals"].keys()) >= {"get", "post"}
    assert set(paths["/api/v1/meals/{meal_id}"].keys()) >= {"delete"}
    assert set(paths["/api/v1/profiles/me"].keys()) >= {"get", "patch"}
    assert set(paths["/api/v1/nutrition/daily"].keys()) >= {"get"}
    assert set(paths["/api/v1/nutrition/score"].keys()) >= {"get"}

    # 9 total operations across these 7 paths, matching the brief's route list.
    operation_count = sum(
        len(paths[p])
        for p in (
            "/api/v1/uploads",
            "/api/v1/meals/today",
            "/api/v1/meals",
            "/api/v1/meals/{meal_id}",
            "/api/v1/profiles/me",
            "/api/v1/nutrition/daily",
            "/api/v1/nutrition/score",
        )
    )
    assert operation_count == 9


def test_meals_without_auth_returns_401_and_does_not_crash_audit_middleware():
    response = client.get("/api/v1/meals")
    assert response.status_code == 401
    assert response.json() == {"error": "Missing authorization header"}


def test_upload_invalid_image_returns_400():
    # resolve_upload_auth verifies a JWT locally (verify_jwt does not touch
    # Supabase), so a valid JWT here reaches the compression step without
    # any network call. The non-image body then fails PIL decoding before
    # anything hits Supabase.
    token = _make_jwt({"sub": "user-123", "email": "t@example.com"})
    response = client.post(
        "/api/v1/uploads",
        headers={"Authorization": f"Bearer {token}"},
        files={"photo": ("not-a-photo.txt", b"this is not an image", "text/plain")},
    )
    assert response.status_code == 400
    assert response.json() == {"error": "Invalid image"}


def test_catch_all_handler_is_registered_on_main_app():
    assert app.exception_handlers[Exception] is unhandled_exception_handler


def test_unhandled_exception_returns_generic_500_and_does_not_log_message(caplog):
    with caplog.at_level(logging.DEBUG):
        response = error_client.get("/__test/boom")

    assert response.status_code == 500
    assert response.json() == {"error": "Internal server error"}

    assert caplog.records, "expected the catch-all handler to log the failure"
    for record in caplog.records:
        assert "secret@example.com" not in record.getMessage()
        assert "secret@example.com" not in str(record.args)
    assert "secret@example.com" not in caplog.text
    assert any(
        "Unhandled RuntimeError (code=None) on GET /__test/boom" in r.getMessage()
        for r in caplog.records
    )


def test_profile_update_rejects_unknown_sex():
    with pytest.raises(ValidationError):
        ProfileUpdate(sex="x")


def test_profile_update_accepts_db_sex_values():
    assert ProfileUpdate(sex="male").sex == "male"
    assert ProfileUpdate(sex="female").sex == "female"
    assert ProfileUpdate().sex is None
