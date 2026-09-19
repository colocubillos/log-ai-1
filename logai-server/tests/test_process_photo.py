"""Unit tests for the uploads background task, fully mocked (no network)."""
from unittest.mock import MagicMock, patch

from app.routers.uploads import _process_photo

_VALID_ANALYSIS = {
    "food_detected": True,
    "dish_name": "Test Dish",
    "brand": None,
    "calories": 100,
    "protein_g": 10,
    "carbs_g": 10,
    "fat_g": 5,
    "fiber_g": 2,
    "sugar_g": 3,
    "sodium_mg": 50,
    "water_ml": 0,
    "portion_size": "one serving",
    "portion_eaten_percent": 100,
    "is_liquid": False,
    "confidence_percent": 90,
    "detection_method": "visual_estimate",
}


def test_process_photo_stays_complete_when_nutrition_refresh_fails():
    mock_sb = MagicMock()

    with patch("app.routers.uploads.get_supabase_client", return_value=mock_sb), \
         patch("app.routers.uploads.analyze_food", return_value=_VALID_ANALYSIS), \
         patch("app.routers.uploads.find_or_create_meal", return_value=("meal-1", "created")), \
         patch("app.routers.uploads.refresh_daily", side_effect=RuntimeError("db down")):
        _process_photo("photo-1", "user-1", b"fake-compressed-bytes", "phone")

    update_calls = mock_sb.table.return_value.update.call_args_list
    statuses = [call.args[0]["status"] for call in update_calls]

    # A refresh_daily failure must never re-mark an already-processed photo FAILED.
    assert "failed" not in statuses

    complete_with_meal = [
        call.args[0] for call in update_calls
        if call.args[0].get("status") == "complete" and "meal_id" in call.args[0]
    ]
    assert len(complete_with_meal) == 1
    assert complete_with_meal[0]["meal_id"] == "meal-1"
