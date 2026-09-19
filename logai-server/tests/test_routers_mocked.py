"""Router behaviour against a mocked Supabase client (no network).

Every place that imports get_supabase_client is patched at its import site so
the routers, the nutrition service and the audit middleware all talk to the
same MagicMock."""
import logging
from contextlib import ExitStack
from datetime import date
from unittest.mock import MagicMock, patch

import httpx
import pytest
from postgrest.exceptions import APIError
from fastapi.testclient import TestClient
from jose import jwt

from app.core.config import settings
from app.core.exceptions import unhandled_exception_handler
from app.main import app
from app.services.goals import calculate_goals
from app.services.nutrition import aggregate_day

client = TestClient(app)

USER_ID = "user-1"
PATCH_TARGETS = (
    "app.routers.profiles.get_supabase_client",
    "app.routers.meals.get_supabase_client",
    "app.services.nutrition.get_supabase_client",
    "app.middleware.audit.get_supabase_client",
)


def _auth_headers() -> dict:
    token = jwt.encode({"sub": USER_ID, "email": "t@example.com"}, settings.supabase_jwt_secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sb():
    mock = MagicMock()
    with ExitStack() as stack:
        for target in PATCH_TARGETS:
            stack.enter_context(patch(target, return_value=mock))
        yield mock


# --- (a) PATCH /api/v1/profiles/me -------------------------------------------

def test_patch_profile_recalculates_goals_and_marks_onboarded(sb):
    table = sb.table.return_value
    current_profile = {
        "id": USER_ID,
        "display_name": "T",
        "weight_kg": None,
        "height_cm": None,
        "age": None,
        "sex": "male",
        "activity_level": "sedentary",
        "goal": "maintain",
        "onboarded": False,
    }
    # _fetch_profile: select().eq().is_().maybe_single().execute()
    table.select.return_value.eq.return_value.is_.return_value.maybe_single.return_value.execute.return_value.data = current_profile

    payload = {
        "weight_kg": 80, "height_cm": 180, "age": 30,
        "sex": "male", "activity_level": "moderate", "goal": "maintain",
    }
    expected_goals = calculate_goals("male", 80, 180, 30, "moderate", "maintain")

    # update().eq().is_().execute() returns the updated row
    updated_row = {**current_profile, **payload, **expected_goals, "onboarded": True}
    table.update.return_value.eq.return_value.is_.return_value.execute.return_value.data = [updated_row]

    response = client.patch("/api/v1/profiles/me", json=payload, headers=_auth_headers())

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["calorie_goal"] == expected_goals["calorie_goal"]
    assert body["onboarded"] is True

    table.update.assert_called_once()
    update_data = table.update.call_args.args[0]
    for key in ("calorie_goal", "protein_goal_g", "carb_goal_g", "fat_goal_g"):
        assert update_data[key] == expected_goals[key]
    assert update_data["onboarded"] is True
    assert update_data["sex"] == "male"
    assert update_data["weight_kg"] == 80
    table.update.return_value.eq.assert_called_once_with("id", USER_ID)


def test_patch_profile_rejects_invalid_sex(sb):
    response = client.patch("/api/v1/profiles/me", json={"sex": "x"}, headers=_auth_headers())
    assert response.status_code == 422
    sb.table.return_value.update.assert_not_called()


# --- (b) DELETE /api/v1/meals/{meal_id} --------------------------------------

def test_delete_meal_is_scoped_to_owner(sb):
    meal_id = "0b7d5a8e-1234-4c9a-9f1e-0123456789ab"
    table = sb.table.return_value

    response = client.delete(f"/api/v1/meals/{meal_id}", headers=_auth_headers())

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "deleted"}

    table.update.assert_called_once()
    assert "deleted_at" in table.update.call_args.args[0]
    first_eq = table.update.return_value.eq
    first_eq.assert_called_once_with("id", meal_id)
    second_eq = first_eq.return_value.eq
    second_eq.assert_called_once_with("user_id", USER_ID)
    second_eq.return_value.execute.assert_called_once()


# --- (c) aggregate_day --------------------------------------------------------

def test_aggregate_day_sums_items_and_falls_back_to_meal_totals():
    sb = MagicMock()
    chain = sb.table.return_value.select.return_value.eq.return_value.is_.return_value.gte.return_value.lt.return_value.execute
    chain.return_value.data = [
        {
            "id": "meal-with-items",
            "total_calories": 999, "total_protein_g": 999, "total_carbs_g": 999, "total_fat_g": 999,
            "meal_items": [
                {"calories": 100, "protein_g": 10, "carbs_g": 20, "fat_g": 5, "fiber_g": 2, "sugar_g": 3, "sodium_mg": 50},
                {"calories": 200, "protein_g": 15, "carbs_g": 30, "fat_g": 8, "fiber_g": 4, "sugar_g": 6, "sodium_mg": 150},
            ],
        },
        {
            "id": "meal-without-items",
            "total_calories": 400, "total_protein_g": 25, "total_carbs_g": 40, "total_fat_g": 12,
            "meal_items": [],
        },
    ]

    with patch("app.services.nutrition.get_supabase_client", return_value=sb):
        totals = aggregate_day(USER_ID, date(2026, 9, 18))

    # items (100+200, 10+15, 20+30, 5+8) + meal fallback (400, 25, 40, 12);
    # the 999 meal-level totals on the itemised meal are ignored.
    assert totals["total_calories"] == 700
    assert totals["total_protein_g"] == 50
    assert totals["total_carbs_g"] == 90
    assert totals["total_fat_g"] == 25
    # fiber/sugar/sodium have no meal-level fallback
    assert totals["total_fiber_g"] == 6
    assert totals["total_sugar_g"] == 9
    assert totals["total_sodium_mg"] == 200
    assert totals["meal_count"] == 2
    assert len(totals["meals"]) == 2

    # The day window is [day, day+1) in UTC.
    gte = sb.table.return_value.select.return_value.eq.return_value.is_.return_value.gte
    gte.assert_called_once_with("started_at", "2026-09-18T00:00:00Z")
    gte.return_value.lt.assert_called_once_with("started_at", "2026-09-19T00:00:00Z")


# --- PostgREST / httpx errors never reach the server log ----------------------

PII_API_ERROR = {
    "message": "failing row contains (secret@example.com)",
    "code": "23514",
    "hint": None,
    "details": "x",
}


def test_pii_bearing_handlers_are_registered_on_main_app():
    assert app.exception_handlers[APIError] is unhandled_exception_handler
    assert app.exception_handlers[httpx.HTTPError] is unhandled_exception_handler
    assert app.exception_handlers[Exception] is unhandled_exception_handler


def test_postgrest_api_error_is_handled_without_reraise_or_pii_in_logs(sb, caplog):
    # _fetch_profile: select().eq().is_().maybe_single().execute()
    sb.table.return_value.select.return_value.eq.return_value.is_.return_value.maybe_single.return_value.execute.side_effect = APIError(PII_API_ERROR)

    # `client` keeps TestClient's default raise_server_exceptions=True: if the
    # APIError were re-raised to the server layer this call would raise instead
    # of returning a response, so getting a 500 back proves the class-specific
    # handler path (ExceptionMiddleware, no re-raise) is the one taken.
    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/v1/profiles/me", headers=_auth_headers())

    assert response.status_code == 500
    assert response.json() == {"error": "Internal server error"}

    assert "secret@example.com" not in caplog.text
    for record in caplog.records:
        assert "secret@example.com" not in record.getMessage()
        assert "secret@example.com" not in str(record.args)
        assert record.exc_info is None
    assert any(
        "Unhandled APIError (code=23514) on GET /api/v1/profiles/me" in r.getMessage()
        for r in caplog.records
    )


def test_httpx_error_is_handled_without_reraise_or_pii_in_logs(sb, caplog):
    sb.table.return_value.select.return_value.eq.return_value.is_.return_value.maybe_single.return_value.execute.side_effect = httpx.ConnectError(
        "connect failed for secret@example.com"
    )

    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/v1/profiles/me", headers=_auth_headers())

    assert response.status_code == 500
    assert response.json() == {"error": "Internal server error"}
    assert "secret@example.com" not in caplog.text
    assert any(
        "Unhandled ConnectError (code=None) on GET /api/v1/profiles/me" in r.getMessage()
        for r in caplog.records
    )
