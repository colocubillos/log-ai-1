"""Add-necklace endpoints: key is minted for the caller only, returned once, stored hashed, capped."""
from unittest.mock import MagicMock, patch

import bcrypt
import jwt
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)
USER_ID = "user-1"


def _auth():
    token = jwt.encode({"sub": USER_ID, "email": "t@example.com"}, settings.supabase_jwt_secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _sb(active_rows):
    sb = MagicMock()
    chain = sb.table.return_value.select.return_value.eq.return_value.eq.return_value
    chain.execute.return_value.data = active_rows
    sb.table.return_value.insert.return_value.execute.return_value.data = [{"id": "row-1"}]
    return sb


def test_create_returns_key_once_and_stores_only_the_hash():
    sb = _sb([])
    with patch("app.routers.devices.get_supabase_client", return_value=sb), \
         patch("scripts.seed_device_key.get_supabase_client", return_value=sb), \
         patch("app.middleware.audit.get_supabase_client", return_value=MagicMock()):
        r = client.post("/api/v1/devices", json={"device_name": "necklace-rishi"}, headers=_auth())
    assert r.status_code == 201
    body = r.json()
    assert body["device_key"].startswith("lg_") and body["device_name"] == "necklace-rishi"
    row = sb.table.return_value.insert.call_args.args[0]
    assert row["user_id"] == USER_ID and row["is_active"] is True
    assert row["key_hash"] != body["device_key"]
    assert bcrypt.checkpw(body["device_key"].encode(), row["key_hash"].encode())


def test_create_refused_at_device_limit():
    sb = _sb([{"id": str(i)} for i in range(5)])
    with patch("app.routers.devices.get_supabase_client", return_value=sb), \
         patch("scripts.seed_device_key.get_supabase_client", return_value=sb), \
         patch("app.middleware.audit.get_supabase_client", return_value=MagicMock()):
        r = client.post("/api/v1/devices", json={}, headers=_auth())
    assert r.status_code == 409
    sb.table.return_value.insert.assert_not_called()


def test_create_without_login_is_401():
    assert client.post("/api/v1/devices", json={}).status_code == 401
