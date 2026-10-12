"""GET /api/v1/uploads/latest: newest photo time, or null."""
from unittest.mock import MagicMock, patch

import jwt
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


def _headers() -> dict:
    token = jwt.encode({"sub": "user-1", "email": "t@example.com"}, settings.supabase_jwt_secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _get(rows):
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = rows
    with patch("app.routers.uploads.get_supabase_client", return_value=sb):
        return client.get("/api/v1/uploads/latest", headers=_headers())


def test_returns_newest_photo_time():
    r = _get([{"created_at": "2026-10-11T08:00:00+00:00"}])
    assert r.status_code == 200 and r.json() == {"last_upload_at": "2026-10-11T08:00:00+00:00"}


def test_null_when_never_uploaded():
    assert _get([]).json() == {"last_upload_at": None}


def test_requires_auth():
    assert client.get("/api/v1/uploads/latest").status_code in (401, 403)
