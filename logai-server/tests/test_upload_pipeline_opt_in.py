"""POST /api/v1/uploads `pipeline` form field, end to end through the real app
with Supabase, storage and the analysis collaborators mocked (no network).

TestClient runs BackgroundTasks before returning, so the pipeline branch the
route picked is visible through which collaborator was called."""
import io
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import bcrypt
import jwt
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import settings
from app.main import app
from app.services.episodes import FrameOutcome

client = TestClient(app)

USER_ID = "user-1"
DEVICE_USER_ID = "9a8b7c6d-0000-4000-8000-000000000002"
DEVICE_KEY = b"necklace-key-1"

_ANALYSIS = {
    "food_detected": True,
    "dish_name": "Test Dish",
    "calories": 100,
    "protein_g": 10,
    "carbs_g": 10,
    "fat_g": 5,
    "confidence_percent": 90,
    "detection_method": "visual_estimate",
}


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 120, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _jwt_headers() -> dict:
    token = jwt.encode({"sub": USER_ID, "email": "t@example.com"}, settings.supabase_jwt_secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def _device_key_supabase() -> MagicMock:
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "id": "6f1c2b1e-0000-4000-8000-000000000001",
            "user_id": DEVICE_USER_ID,
            "device_name": "necklace-1",
            "key_hash": bcrypt.hashpw(DEVICE_KEY, bcrypt.gensalt()).decode(),
        }
    ]
    return sb


@pytest.fixture
def mocks():
    """Every side effect of upload_photo + _process_photo, mocked at its import site."""
    m = {}
    with ExitStack() as stack:
        m["sb"] = MagicMock()
        stack.enter_context(patch("app.routers.uploads.get_supabase_client", return_value=m["sb"]))
        stack.enter_context(patch("app.middleware.audit.get_supabase_client", return_value=MagicMock()))
        stack.enter_context(patch("app.core.security.get_supabase_client", return_value=_device_key_supabase()))
        m["storage"] = stack.enter_context(
            patch("app.routers.uploads.upload_to_storage", return_value="user/photo.jpg")
        )
        m["gate"] = stack.enter_context(patch("app.routers.uploads.check_food_present", return_value=True))
        m["handle"] = stack.enter_context(
            patch("app.routers.uploads.handle_frame", return_value=FrameOutcome("opened", "ep-1", None))
        )
        m["finalize"] = stack.enter_context(patch("app.routers.uploads.finalize_episode"))
        m["analyze"] = stack.enter_context(patch("app.routers.uploads.analyze_food", return_value=_ANALYSIS))
        m["meal"] = stack.enter_context(
            patch("app.routers.uploads.find_or_create_meal", return_value=("meal-1", "created"))
        )
        m["refresh"] = stack.enter_context(patch("app.routers.uploads.refresh_daily"))
        yield m


def _post(headers: dict, data: dict | None = None):
    return client.post(
        "/api/v1/uploads",
        headers=headers,
        files={"photo": ("frame.jpg", _jpeg(), "image/jpeg")},
        data=data or {},
    )


def test_jwt_upload_with_pipeline_episode_runs_episode_path_with_phone_source(mocks):
    response = _post(_jwt_headers(), {"pipeline": "episode"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "accepted"
    assert body["pipeline"] == "episode"
    assert body["photo_id"]

    mocks["gate"].assert_called_once()
    mocks["handle"].assert_called_once()
    assert mocks["handle"].call_args.args[0] == USER_ID
    assert mocks["handle"].call_args.args[1] == body["photo_id"]
    assert mocks["handle"].call_args.kwargs == {"source": "phone"}
    mocks["analyze"].assert_not_called()
    mocks["meal"].assert_not_called()
    mocks["refresh"].assert_not_called()


def test_jwt_upload_without_pipeline_keeps_legacy_path(mocks):
    response = _post(_jwt_headers())

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "accepted"
    assert body["pipeline"] == "legacy"

    mocks["analyze"].assert_called_once()
    mocks["meal"].assert_called_once()
    assert mocks["meal"].call_args.args[2] == "phone"
    mocks["refresh"].assert_called_once()
    mocks["gate"].assert_not_called()
    mocks["handle"].assert_not_called()


def test_jwt_upload_with_pipeline_legacy_is_the_default(mocks):
    response = _post(_jwt_headers(), {"pipeline": "legacy"})

    assert response.status_code == 200, response.text
    assert response.json()["pipeline"] == "legacy"
    mocks["analyze"].assert_called_once()
    mocks["handle"].assert_not_called()


def test_device_key_upload_ignores_pipeline_field(mocks):
    headers = {"Authorization": f"Bearer {DEVICE_KEY.decode()}"}
    response = _post(headers, {"pipeline": "legacy"})

    assert response.status_code == 200, response.text
    assert response.json()["pipeline"] == "episode"

    mocks["handle"].assert_called_once()
    assert mocks["handle"].call_args.args[0] == DEVICE_USER_ID
    assert mocks["handle"].call_args.kwargs == {"source": "necklace"}
    mocks["analyze"].assert_not_called()


def test_invalid_pipeline_value_is_422_and_touches_nothing(mocks):
    response = _post(_jwt_headers(), {"pipeline": "bogus"})

    assert response.status_code == 422
    mocks["storage"].assert_not_called()
    mocks["sb"].table.assert_not_called()
    mocks["handle"].assert_not_called()
    mocks["analyze"].assert_not_called()


def test_openapi_documents_pipeline_as_a_form_field():
    spec = client.get("/openapi.json").json()
    op = spec["paths"]["/api/v1/uploads"]["post"]
    assert "pipeline=episode" in op["description"]
    assert "form field" in op["description"]

    schema_ref = op["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    schema = spec["components"]["schemas"][schema_ref.rsplit("/", 1)[1]]
    assert set(schema["properties"]) == {"photo", "pipeline"}
    assert schema["properties"]["pipeline"]["enum"] == ["legacy", "episode"]
    assert schema["properties"]["pipeline"]["default"] == "legacy"


# --- `eating` in the response: the necklace switches to tracking on true ------

@pytest.mark.parametrize("gate_answer", [True, False])
def test_necklace_upload_answers_eating_in_the_response(mocks, gate_answer):
    mocks["gate"].return_value = gate_answer
    response = _post({"Authorization": f"Bearer {DEVICE_KEY.decode()}"})

    assert response.status_code == 200, response.text
    assert response.json()["eating"] is gate_answer
    # The gate ran once, in the request; the background task reused its answer.
    mocks["gate"].assert_called_once()
    assert mocks["handle"].call_args.args[3] is gate_answer


def test_gate_failure_answers_null_and_background_retries_it(mocks):
    mocks["gate"].side_effect = [RuntimeError("openai down"), True]
    response = _post({"Authorization": f"Bearer {DEVICE_KEY.decode()}"})

    assert response.status_code == 200, response.text
    assert response.json()["eating"] is None
    assert mocks["gate"].call_count == 2
    assert mocks["handle"].call_args.args[3] is True


def test_legacy_upload_has_no_eating_answer(mocks):
    assert _post(_jwt_headers()).json()["eating"] is None
