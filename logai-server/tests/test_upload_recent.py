"""GET /api/v1/uploads/recent: newest photos with signed URLs."""
from unittest.mock import MagicMock, patch

import jwt
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


def _headers() -> dict:
    token = jwt.encode({"sub": "user-1", "email": "t@example.com"}, settings.supabase_jwt_secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _get(rows, urls, query=""):
    sb = MagicMock()
    chain = sb.table.return_value.select.return_value.eq.return_value.order.return_value
    chain.limit.return_value.execute.return_value.data = rows
    with patch("app.routers.uploads.get_supabase_client", return_value=sb), patch(
        "app.routers.episodes._signed_urls", return_value=urls
    ):
        r = client.get(f"/api/v1/uploads/recent{query}", headers=_headers())
    return r, sb, chain


def test_lists_photos_with_signed_urls():
    rows = [
        {"id": "p2", "created_at": "2026-12-03T09:00:05+00:00", "storage_path": "u/p2.jpg", "meal_id": None},
        {"id": "p1", "created_at": "2026-12-03T09:00:00+00:00", "storage_path": "u/p1.jpg", "meal_id": "m1"},
    ]
    r, sb, _ = _get(rows, {"u/p2.jpg": "https://signed/p2", "u/p1.jpg": "https://signed/p1"})
    assert r.status_code == 200
    assert r.json() == {
        "photos": [
            {"id": "p2", "created_at": "2026-12-03T09:00:05+00:00", "meal_id": None, "url": "https://signed/p2"},
            {"id": "p1", "created_at": "2026-12-03T09:00:00+00:00", "meal_id": "m1", "url": "https://signed/p1"},
        ]
    }
    sb.table.return_value.select.return_value.eq.assert_called_once_with("user_id", "user-1")


def test_missing_url_is_null_and_limit_is_capped():
    r, _, chain = _get([{"id": "p1", "created_at": None, "storage_path": "u/p1.jpg", "meal_id": None}], {}, "?limit=999")
    assert r.json()["photos"][0]["url"] is None
    chain.limit.assert_called_once_with(100)


def test_empty():
    assert _get([], {})[0].json() == {"photos": []}


def test_requires_auth():
    assert client.get("/api/v1/uploads/recent").status_code in (401, 403)
