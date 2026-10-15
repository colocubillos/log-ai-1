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


# --- claim code flow -------------------------------------------------------

def _claim_sb(pending_rows, update_data):
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.gte.return_value.execute.return_value.data = pending_rows
    sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.return_value.data = update_data
    return sb


def test_claim_code_stores_only_the_hash_of_an_inactive_row():
    sb = _sb([])
    with patch("app.routers.devices.get_supabase_client", return_value=sb), \
         patch("app.middleware.audit.get_supabase_client", return_value=MagicMock()):
        r = client.post("/api/v1/devices/claim-code", json={"device_name": "necklace-rishi"}, headers=_auth())
    assert r.status_code == 201
    code = r.json()["code"]
    assert len(code) == 6 and r.json()["expires_in"] == 600
    row = sb.table.return_value.insert.call_args.args[0]
    assert row["user_id"] == USER_ID and row["is_active"] is False
    assert row["key_hash"] != code and bcrypt.checkpw(code.encode(), row["key_hash"].encode())


def test_claim_with_right_code_returns_a_key_and_activates_the_row():
    code_hash = bcrypt.hashpw(b"K7M4Q2", bcrypt.gensalt()).decode()
    sb = _claim_sb([{"id": "row-1", "key_hash": code_hash}], [{"id": "row-1"}])
    with patch("app.routers.devices.get_supabase_client", return_value=sb), \
         patch("app.middleware.audit.get_supabase_client", return_value=MagicMock()):
        r = client.post("/api/v1/devices/claim", json={"code": " k7m4q2 "})
    assert r.status_code == 200
    key = r.json()["device_key"]
    update = sb.table.return_value.update.call_args.args[0]
    assert update["is_active"] is True
    assert bcrypt.checkpw(key.encode(), update["key_hash"].encode())


def test_claim_with_wrong_or_already_used_code_is_404():
    code_hash = bcrypt.hashpw(b"K7M4Q2", bcrypt.gensalt()).decode()
    wrong = _claim_sb([{"id": "row-1", "key_hash": code_hash}], [{"id": "row-1"}])
    used = _claim_sb([{"id": "row-1", "key_hash": code_hash}], [])  # lost the race: update matched nothing
    for sb, code in ((wrong, "AAAAAA"), (used, "K7M4Q2")):
        with patch("app.routers.devices.get_supabase_client", return_value=sb), \
             patch("app.middleware.audit.get_supabase_client", return_value=MagicMock()):
            assert client.post("/api/v1/devices/claim", json={"code": code}).status_code == 404


def test_claim_code_requires_login():
    assert client.post("/api/v1/devices/claim-code", json={}).status_code == 401
