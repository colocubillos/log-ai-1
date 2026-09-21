"""Unit tests for the uploads background task, fully mocked (no network)."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from app.routers.uploads import _process_photo
from app.services.episodes import FrameOutcome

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
        _process_photo("photo-1", "user-1", b"fake-compressed-bytes", "phone", use_episodes=False)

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


def test_phone_upload_keeps_legacy_analyze_path_and_never_touches_food_gate():
    mock_sb = MagicMock()

    with patch("app.routers.uploads.get_supabase_client", return_value=mock_sb), \
         patch("app.routers.uploads.analyze_food", return_value=_VALID_ANALYSIS) as analyze, \
         patch("app.routers.uploads.check_food_present") as gate, \
         patch("app.routers.uploads.handle_frame") as handle, \
         patch("app.routers.uploads.finalize_episode") as finalize, \
         patch("app.routers.uploads.find_or_create_meal", return_value=("meal-1", "created")), \
         patch("app.routers.uploads.refresh_daily") as refresh:
        _process_photo("photo-1", "user-1", b"fake-compressed-bytes", "phone", use_episodes=False)

    analyze.assert_called_once_with(b"fake-compressed-bytes")
    gate.assert_not_called()
    handle.assert_not_called()
    finalize.assert_not_called()
    refresh.assert_called_once()


def test_phone_frame_with_episode_opt_in_uses_food_gate_and_records_phone_source():
    """A signed-in caller that sent pipeline=episode is routed like a necklace
    frame, but the episode keeps the truthful `phone` source."""
    mock_sb = MagicMock()

    with patch("app.routers.uploads.get_supabase_client", return_value=mock_sb), \
         patch("app.routers.uploads.check_food_present", return_value=True) as gate, \
         patch("app.routers.uploads.handle_frame", return_value=FrameOutcome("opened", "ep-1", None)) as handle, \
         patch("app.routers.uploads.finalize_episode") as finalize, \
         patch("app.routers.uploads.analyze_food") as analyze, \
         patch("app.routers.uploads.find_or_create_meal") as meal, \
         patch("app.routers.uploads.refresh_daily") as refresh:
        _process_photo("photo-9", "user-1", b"phone-frame", "phone", use_episodes=True)

    gate.assert_called_once_with(b"phone-frame")
    handle.assert_called_once()
    assert handle.call_args.args[:2] == ("user-1", "photo-9")
    assert handle.call_args.args[3] is True
    assert handle.call_args.kwargs == {"source": "phone"}
    analyze.assert_not_called()
    meal.assert_not_called()
    refresh.assert_not_called()
    finalize.assert_not_called()

    statuses = [call.args[0]["status"] for call in mock_sb.table.return_value.update.call_args_list]
    assert statuses == ["analyzing", "complete"]


# --- necklace frames go through the episode state machine -------------------------

def _necklace_run(gate_result, outcome, finalize_side_effect=None):
    """Run _process_photo for a necklace frame with every collaborator mocked.
    Returns (events, mocks) where events is the ordered list of photo status
    writes and finalize calls, so ordering can be asserted."""
    events = []
    mock_sb = MagicMock()

    def _update(payload):
        events.append(("status", payload["status"]))
        return MagicMock()

    mock_sb.table.return_value.update.side_effect = _update

    def _finalize(episode_id):
        events.append(("finalize", episode_id))
        if finalize_side_effect is not None:
            raise finalize_side_effect

    mocks = {}
    with patch("app.routers.uploads.get_supabase_client", return_value=mock_sb), \
         patch("app.routers.uploads.check_food_present", return_value=gate_result) as gate, \
         patch("app.routers.uploads.handle_frame", return_value=outcome) as handle, \
         patch("app.routers.uploads.finalize_episode", side_effect=_finalize) as finalize, \
         patch("app.routers.uploads.analyze_food") as analyze, \
         patch("app.routers.uploads.find_or_create_meal") as meal, \
         patch("app.routers.uploads.refresh_daily") as refresh:
        _process_photo("photo-7", "user-1", b"frame-bytes", "necklace", use_episodes=True)
        mocks.update(gate=gate, handle=handle, finalize=finalize, analyze=analyze, meal=meal, refresh=refresh)
    return events, mocks


def test_necklace_frame_uses_food_gate_and_handle_frame_never_analyze_food():
    events, m = _necklace_run(True, FrameOutcome("opened", "ep-1", None))

    m["gate"].assert_called_once_with(b"frame-bytes")
    m["analyze"].assert_not_called()
    m["meal"].assert_not_called()
    m["refresh"].assert_not_called()

    args = m["handle"].call_args.args
    assert args[0] == "user-1"
    assert args[1] == "photo-7"
    assert isinstance(args[2], datetime) and args[2].tzinfo is timezone.utc
    assert args[3] is True
    assert m["handle"].call_args.kwargs == {"source": "necklace"}

    assert events == [("status", "analyzing"), ("status", "complete")]
    m["finalize"].assert_not_called()


def test_necklace_non_food_frame_passes_false_to_handle_frame():
    events, m = _necklace_run(False, FrameOutcome("ignored", None, None))

    assert m["handle"].call_args.args[3] is False
    assert events == [("status", "analyzing"), ("status", "complete")]


def test_necklace_frame_finalizes_closed_episode_after_marking_complete():
    events, m = _necklace_run(True, FrameOutcome("opened", "ep-new", "ep-old"))

    assert events == [("status", "analyzing"), ("status", "complete"), ("finalize", "ep-old")]
    m["finalize"].assert_called_once_with("ep-old")


def test_necklace_frame_finalize_failure_does_not_mark_photo_failed():
    events, m = _necklace_run(
        True, FrameOutcome("ignored", None, "ep-old"), finalize_side_effect=RuntimeError("vlm down")
    )

    statuses = [value for kind, value in events if kind == "status"]
    assert statuses == ["analyzing", "complete"]
    assert ("finalize", "ep-old") in events


def test_necklace_frame_marks_failed_when_handle_frame_raises():
    events = []
    mock_sb = MagicMock()

    def _update(payload):
        events.append(payload["status"])
        return MagicMock()

    mock_sb.table.return_value.update.side_effect = _update

    with patch("app.routers.uploads.get_supabase_client", return_value=mock_sb), \
         patch("app.routers.uploads.check_food_present", return_value=True), \
         patch("app.routers.uploads.handle_frame", side_effect=RuntimeError("db down")), \
         patch("app.routers.uploads.finalize_episode") as finalize:
        _process_photo("photo-7", "user-1", b"frame-bytes", "necklace", use_episodes=True)

    assert events == ["analyzing", "failed"]
    finalize.assert_not_called()
