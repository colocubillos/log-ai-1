from fastapi.testclient import TestClient
from jose import jwt

from app.core.config import settings
from app.main import app

client = TestClient(app)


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
