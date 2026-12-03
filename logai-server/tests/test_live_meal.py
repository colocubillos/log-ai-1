"""Live meal: a provisional meal while an episode is open, so the dashboard
shows food within seconds instead of after the episode closes. Fully mocked."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import settings
from app.routers.uploads import _process_photo
from app.services import episodes, meal_state
from app.services.episode_analysis import EpisodeAnalysis, EpisodeItem
from app.services.episodes import FrameOutcome, should_refresh_live, update_live_meal
from tests.test_routers_episodes import FakeSupabase, Result

FULL = {"calories": 600, "protein_g": 30, "carbs_g": 70, "fat_g": 20, "fiber_g": 6, "sugar_g": 5, "sodium_mg": 900, "water_ml": 0}
ZERO = {k: 0 for k in FULL}


def _episode(**overrides):
    row = {
        "id": "ep-1", "user_id": "user-1", "state": "open", "source": "necklace",
        "opened_at": "2026-11-08T12:00:00+00:00", "last_food_at": "2026-11-08T12:00:00+00:00",
        "frame_count": 1, "meal_id": None, "brand_hint": None,
    }
    row.update(overrides)
    return row


def _analysis(items=None, eating=True):
    if items is None:
        items = [EpisodeItem(
            dish_name="Pasta", portion_grams_start=350, consumed_fraction=0.0,
            nutrition_full_portion=FULL, nutrition_consumed=ZERO,
        )]
    return EpisodeAnalysis(
        wearer_eating=eating, wearer_confidence=0.9, items=items,
        provider="openai", model="gpt-4o", raw_text="{}", latency_ms=10,
    )


# --- schedule -----------------------------------------------------------------

def test_refresh_schedule_is_first_frame_then_doubling():
    due = [n for n in range(1, 100) if should_refresh_live(n)]
    assert due == [1, 3, 6, 12, 24, 48, 96]


# --- update_live_meal ---------------------------------------------------------

@pytest.fixture
def live():
    with patch.object(episodes, "get_supabase_client", return_value=MagicMock()), \
         patch.object(episodes, "select_sampled_photos", return_value=["p1"]) as sample, \
         patch.object(episodes, "_sampled_photo_rows", return_value=[{"id": "p1"}]), \
         patch.object(episodes, "load_frames", return_value=[(datetime.now(timezone.utc), b"img")]), \
         patch.object(episodes, "log_live_meal", return_value="meal-1") as log, \
         patch.object(settings, "analysis_providers", "openai,gemini"):
        yield {"sample": sample, "log": log}


def test_first_frame_writes_a_live_meal_at_full_portion(live):
    calls = []

    def runner(frames, providers, total, brand):
        calls.append(providers)
        return {"openai": _analysis()}

    with patch.object(episodes, "get_episode", return_value=_episode(frame_count=1)):
        assert update_live_meal("ep-1", run_analysis=runner) == "meal-1"

    assert calls == [["openai"]]  # primary only, no Gemini shadow
    live["sample"].assert_called_once_with("ep-1", k=settings.live_meal_max_frames)
    (_, items), _ = live["log"].call_args
    # Nothing eaten yet on frame 1: the live meal counts the plate, not 0 kcal.
    assert items[0]["calories"] == 600 and items[0]["portion_eaten_percent"] == 100


@pytest.mark.parametrize("episode", [
    _episode(frame_count=2),          # not due
    _episode(state="closed"),         # already closing
    None,                             # gone
])
def test_no_write_when_not_due_or_not_open(live, episode):
    runner = MagicMock()
    with patch.object(episodes, "get_episode", return_value=episode):
        assert update_live_meal("ep-1", run_analysis=runner) is None
    runner.assert_not_called()
    live["log"].assert_not_called()


def test_failed_or_empty_analysis_writes_nothing_and_never_raises(live):
    with patch.object(episodes, "get_episode", return_value=_episode()):
        assert update_live_meal("ep-1", run_analysis=lambda *a: {"openai": RuntimeError("down")}) is None
        assert update_live_meal("ep-1", run_analysis=lambda *a: {"openai": _analysis(items=[])}) is None
        assert update_live_meal("ep-1", run_analysis=MagicMock(side_effect=RuntimeError("boom"))) is None
    live["log"].assert_not_called()


def test_disabled_flag_skips_everything(live):
    with patch.object(settings, "live_meal_enabled", False), \
         patch.object(episodes, "get_episode") as get:
        assert update_live_meal("ep-1") is None
    get.assert_not_called()


# --- log_live_meal / drop_live_meal ----------------------------------------------

@pytest.fixture
def sb():
    fake = FakeSupabase()
    with patch.object(meal_state, "get_supabase_client", return_value=fake), \
         patch.object(meal_state, "refresh_daily_quietly") as refresh:
        fake.refresh = refresh
        yield fake


ITEM = meal_state.live_item_payload({"dish_name": "Pasta", "nutrition_full_portion": FULL, "portion_grams_start": 350})


def test_log_live_meal_creates_active_meal_linked_while_open(sb):
    sb.on("eating_episodes", "select", Result(data=[_episode()]))
    sb.on("meals", "insert", Result(data=[{"id": "meal-1"}]))
    sb.on("meal_items", "insert", Result(data=[{"id": "item-1"}]))
    sb.on("meal_items", "select", Result(data=[{"calories": 600}]))
    sb.on("eating_episodes", "update", Result(data=[{"id": "ep-1"}]))

    assert meal_state.log_live_meal(_episode(), [ITEM]) == "meal-1"

    assert sb.one("meals", "insert").payload["state"] == "active"
    link = sb.one("eating_episodes", "update")
    assert link.payload == {"meal_id": "meal-1"} and link.eq("state") == "open"
    sb.refresh.assert_called_once()


def test_log_live_meal_updates_existing_meal_in_place(sb):
    sb.on("eating_episodes", "select", Result(data=[_episode(meal_id="meal-1")]))
    sb.on("meal_items", "insert", Result(data=[{"id": "item-2"}]))

    assert meal_state.log_live_meal(_episode(), [ITEM]) == "meal-1"
    assert sb.of("meals", "insert") == []
    assert sb.of("meal_items", "insert")


def test_log_live_meal_never_writes_once_the_episode_closed(sb):
    sb.on("eating_episodes", "select", Result(data=[_episode(state="closed", meal_id="meal-1")]))
    assert meal_state.log_live_meal(_episode(), [ITEM]) is None
    assert [q for q in sb.queries if q.op != "select"] == []


def test_log_live_meal_lost_link_race_soft_deletes_its_meal(sb):
    sb.on("eating_episodes", "select", Result(data=[_episode()]))
    sb.on("meals", "insert", Result(data=[{"id": "meal-1"}]))
    sb.on("meal_items", "insert", Result(data=[{"id": "item-1"}]))
    # link update returns no rows: another worker linked first / episode closed
    assert meal_state.log_live_meal(_episode(), [ITEM]) is None
    assert any("deleted_at" in (q.payload or {}) for q in sb.of("meals", "update"))


def test_drop_live_meal_soft_deletes_and_unlinks(sb):
    meal_state.drop_live_meal(_episode(state="dismissed", meal_id="meal-1"))
    assert "deleted_at" in sb.one("meals", "update").payload
    unlink = sb.one("eating_episodes", "update")
    assert unlink.payload == {"meal_id": None} and unlink.eq("meal_id") == "meal-1"
    sb.refresh.assert_called_once()


def test_drop_live_meal_without_meal_is_a_noop(sb):
    meal_state.drop_live_meal(_episode())
    assert sb.queries == []


# --- finalize false alarm --------------------------------------------------------

def test_finalize_dismissal_drops_the_live_meal():
    sb = MagicMock()
    closed = _episode(state="closed", frame_count=2, meal_id="meal-1", analysis_attempts=0)
    dismissed = {**closed, "state": "dismissed"}
    tbl = sb.table.return_value
    tbl.update.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = [closed]
    tbl.update.return_value.eq.return_value.eq.return_value.execute.return_value.data = [dismissed]
    with patch.object(episodes, "get_supabase_client", return_value=sb), \
         patch.object(episodes, "get_episode", return_value=closed), \
         patch.object(episodes, "drop_live_meal") as drop:
        assert episodes.finalize_episode("ep-1")["state"] == "dismissed"
    drop.assert_called_once_with(dismissed)


# --- upload task wiring -----------------------------------------------------------

@pytest.mark.parametrize("action, expect_live", [("opened", True), ("attached", True), ("ignored", False)])
def test_process_photo_refreshes_live_meal_for_food_frames(action, expect_live):
    outcome = FrameOutcome(action, "ep-1" if action != "ignored" else None, None)
    with patch("app.routers.uploads.get_supabase_client", return_value=MagicMock()), \
         patch("app.routers.uploads.check_food_present") as gate, \
         patch("app.routers.uploads.handle_frame", return_value=outcome), \
         patch("app.routers.uploads.update_live_meal") as live:
        _process_photo("p1", "user-1", b"img", "necklace", use_episodes=True, food_positive=action != "ignored")
    gate.assert_not_called()  # the request already ran the gate
    assert live.called is expect_live
