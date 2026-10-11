"""Device-key fallback in resolve_upload_auth, with Supabase fully mocked."""
from unittest.mock import MagicMock, patch

import bcrypt
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from app.core.exceptions import AppException, app_exception_handler
from app.core.security import resolve_upload_auth

app = FastAPI()
app.add_exception_handler(AppException, app_exception_handler)


@app.get("/whoami")
def whoami(request: Request, user: dict = Depends(resolve_upload_auth)):
    return {"user": user, "state_user_id": request.state.user_id}


client = TestClient(app)

ROW_ID = "6f1c2b1e-0000-4000-8000-000000000001"
ROW_USER_ID = "9a8b7c6d-0000-4000-8000-000000000002"


def _mock_supabase_with_row(key: bytes) -> MagicMock:
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "id": ROW_ID,
            "user_id": ROW_USER_ID,
            "device_name": "necklace-1",
            "key_hash": bcrypt.hashpw(key, bcrypt.gensalt()).decode(),
        }
    ]
    return sb


def test_device_key_matches_and_touches_last_seen():
    sb = _mock_supabase_with_row(b"necklace-key-1")

    with patch("app.core.security.get_supabase_client", return_value=sb):
        response = client.get("/whoami", headers={"Authorization": "Bearer necklace-key-1"})

    assert response.status_code == 200
    body = response.json()
    assert body["user"]["id"] == ROW_USER_ID
    assert body["user"]["source"] == "device_key"
    assert body["user"]["email"] == ""
    assert body["state_user_id"] == ROW_USER_ID

    # The select only hits the necessary columns, including key_hash.
    sb.table.return_value.select.assert_called_once_with("id, user_id, device_name, key_hash")

    # last_seen_at is written against this key's id, not the owning user.
    update = sb.table.return_value.update
    update.assert_called_once()
    assert "last_seen_at" in update.call_args.args[0]
    update.return_value.eq.assert_called_once_with("id", ROW_ID)
    update.return_value.eq.return_value.execute.assert_called_once()


def test_device_key_wrong_key_is_rejected():
    sb = _mock_supabase_with_row(b"necklace-key-1")

    with patch("app.core.security.get_supabase_client", return_value=sb):
        response = client.get("/whoami", headers={"Authorization": "Bearer wrong-key"})

    assert response.status_code == 401
    assert response.json() == {"error": "Invalid credentials"}
    sb.table.return_value.update.assert_not_called()


def test_device_key_skips_rows_with_unusable_hash():
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {"id": "row-empty", "user_id": "u-1", "device_name": "a", "key_hash": ""},
        {"id": "row-garbage", "user_id": "u-2", "device_name": "b", "key_hash": "not-a-bcrypt-hash"},
        {
            "id": ROW_ID,
            "user_id": ROW_USER_ID,
            "device_name": "c",
            "key_hash": bcrypt.hashpw(b"necklace-key-1", bcrypt.gensalt()).decode(),
        },
    ]

    with patch("app.core.security.get_supabase_client", return_value=sb):
        response = client.get("/whoami", headers={"Authorization": "Bearer necklace-key-1"})

    assert response.status_code == 200
    assert response.json()["user"]["id"] == ROW_USER_ID
    sb.table.return_value.update.return_value.eq.assert_called_once_with("id", ROW_ID)
