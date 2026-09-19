from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from jose import jwt

from app.core.config import settings
from app.core.exceptions import AppException, app_exception_handler
from app.core.security import get_current_user

app = FastAPI()
app.add_exception_handler(AppException, app_exception_handler)


@app.get("/whoami")
def whoami(request: Request, user: dict = Depends(get_current_user)):
    return {"user": user, "state_user_id": request.state.user_id}


client = TestClient(app)


def _make_jwt(payload: dict) -> str:
    return jwt.encode(payload, settings.supabase_jwt_secret, algorithm="HS256")


def test_whoami_valid_token():
    token = _make_jwt({"sub": "user-123", "email": "t@example.com"})
    response = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["id"] == "user-123"
    assert body["state_user_id"] == "user-123"


def test_whoami_missing_header():
    response = client.get("/whoami")
    assert response.status_code == 401
    assert response.json() == {"error": "Missing authorization header"}


def test_whoami_garbage_token():
    response = client.get("/whoami", headers={"Authorization": "Bearer garbage"})
    assert response.status_code == 401
