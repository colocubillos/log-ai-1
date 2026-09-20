"""Unit tests for the eating-episode state machine (services/episodes.py),
fully mocked — no network. Every Supabase chain is built explicitly and the
assertions are on the payloads the service sends, not on "was it called"."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from postgrest.exceptions import APIError

from app.core.config import settings
from app.services import episodes
from app.services.episodes import (
    FrameOutcome,
    attach_frame,
    close_episode,
    close_stale_episodes,
    finalize_episode,
    handle_frame,
    is_idle,
    open_episode,
    sample_indexes,
    select_sampled_photos,
)

USER = "user-1"
PHOTO = "photo-9"
NOW = datetime(2026, 9, 19, 12, 0, 0, tzinfo=timezone.utc)
IDLE = timedelta(minutes=settings.episode_idle_minutes)


def _result(data):
    res = MagicMock()
    res.data = data
    return res


def _episode(**overrides) -> dict:
    row = {
        "id": "ep-1",
        "user_id": USER,
        "state": "open",
        "source": "necklace",
        "opened_at": (NOW - timedelta(minutes=3)).isoformat(),
        "last_food_at": (NOW - timedelta(minutes=1)).isoformat(),
        "closed_at": None,
        "frame_count": 4,
        "sampled_photo_ids": [],
        "analysis_attempts": 0,
    }
    row.update(overrides)
    return row


@pytest.fixture
def sb():
    """Per-table MagicMocks so eating_episodes and photos chains are distinct."""
    episodes_tbl = MagicMock(name="eating_episodes")
    photos_tbl = MagicMock(name="photos")
    tables = {"eating_episodes": episodes_tbl, "photos": photos_tbl}
    client = MagicMock()
    client.table.side_effect = lambda name: tables[name]
    with patch("app.services.episodes.get_supabase_client", return_value=client):
        yield SimpleNamespace(episodes=episodes_tbl, photos=photos_tbl)


# Chain shortcuts — each mirrors exactly one query shape in the service.

def _open_episode_query(sb):
    # get_open_episode: select().eq(user).eq(state).limit().execute()
    return sb.episodes.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute


def _episode_by_id_query(sb):
    # get_episode: select().eq(id).limit().execute()
    return sb.episodes.select.return_value.eq.return_value.limit.return_value.execute


def _conditional_update(sb):
    # attach/close/dismiss/sampled: update().eq(id).eq(state).execute()
    return sb.episodes.update.return_value.eq.return_value.eq.return_value.execute


def _claim_update(sb):
    # finalize_episode claim: update({analysis_attempts}).eq(id).eq(state).eq(attempts).execute()
    return sb.episodes.update.return_value.eq.return_value.eq.return_value.eq.return_value.execute


def _photos_by_episode(sb):
    # close_episode recount: select("id").eq(episode_id).execute()
    return sb.photos.select.return_value.eq.return_value.execute


def _photos_ordered(sb):
    # select_sampled_photos: select().eq().order().order().execute()
    return sb.photos.select.return_value.eq.return_value.order.return_value.order.return_value.execute


def _episode_update_payloads(sb) -> list[dict]:
    return [call.args[0] for call in sb.episodes.update.call_args_list]


def _photo_update_payloads(sb) -> list[dict]:
    return [call.args[0] for call in sb.photos.update.call_args_list]


# --- sample_indexes -------------------------------------------------------------

def test_sample_indexes_returns_all_when_n_at_most_k():
    assert sample_indexes(3, 7) == [0, 1, 2]
    assert sample_indexes(7, 7) == [0, 1, 2, 3, 4, 5, 6]
    assert sample_indexes(0, 7) == []


def test_sample_indexes_spreads_k_unique_picks_including_first_and_last():
    picks = sample_indexes(62, 7)
    assert len(picks) == 7
    assert len(set(picks)) == 7
    assert picks[0] == 0
    assert picks[-1] == 61
    assert picks == sorted(picks)
    assert all(0 <= i < 62 for i in picks)


def test_sample_indexes_k_one_and_n_one_edges():
    assert sample_indexes(1, 1) == [0]
    assert sample_indexes(5, 1) == [0]
    assert sample_indexes(1, 7) == [0]
    assert sample_indexes(5, 0) == []


# --- is_idle --------------------------------------------------------------------

def test_is_idle_exactly_at_window_is_idle():
    ep = _episode(last_food_at=(NOW - IDLE).isoformat())
    assert is_idle(ep, NOW) is True


def test_is_idle_one_second_short_is_not_idle():
    ep = _episode(last_food_at=(NOW - IDLE + timedelta(seconds=1)).isoformat())
    assert is_idle(ep, NOW) is False


def test_is_idle_honors_override_and_z_suffix_timestamps():
    ep = _episode(last_food_at=(NOW - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert is_idle(ep, NOW) is False
    assert is_idle(ep, NOW, idle_minutes=3) is True
    assert is_idle(ep, NOW, idle_minutes=2) is True
    assert is_idle(ep, NOW, idle_minutes=4) is False


# --- handle_frame ---------------------------------------------------------------

def test_handle_frame_opens_episode_when_none_open_and_food(sb):
    _open_episode_query(sb).return_value = _result([])
    sb.episodes.insert.return_value.execute.return_value = _result([_episode(id="ep-new", frame_count=1)])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=True)

    assert outcome == FrameOutcome("opened", "ep-new", None)
    inserted = sb.episodes.insert.call_args.args[0]
    assert inserted["user_id"] == USER
    assert inserted["state"] == "open"
    assert inserted["source"] == "necklace"
    assert inserted["frame_count"] == 1
    assert inserted["opened_at"] == NOW.isoformat()
    assert inserted["last_food_at"] == NOW.isoformat()
    assert _photo_update_payloads(sb) == [{"episode_id": "ep-new"}]
    sb.photos.update.return_value.eq.assert_called_once_with("id", PHOTO)
    sb.episodes.update.assert_not_called()


def test_handle_frame_attaches_to_open_episode(sb):
    ep = _episode(frame_count=4)
    _open_episode_query(sb).return_value = _result([ep])
    _conditional_update(sb).return_value = _result([_episode(frame_count=5, last_food_at=NOW.isoformat())])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=True)

    assert outcome == FrameOutcome("attached", "ep-1", None)
    sb.episodes.insert.assert_not_called()
    payloads = _episode_update_payloads(sb)
    assert payloads == [{"last_food_at": NOW.isoformat(), "frame_count": 5}]
    # Conditional on the episode still being open.
    update_chain = sb.episodes.update.return_value
    assert update_chain.eq.call_args.args == ("id", "ep-1")
    assert update_chain.eq.return_value.eq.call_args.args == ("state", "open")
    assert _photo_update_payloads(sb) == [{"episode_id": "ep-1"}]


def test_handle_frame_non_food_is_ignored_but_still_closes_idle_episode(sb):
    ep = _episode(last_food_at=(NOW - IDLE - timedelta(minutes=1)).isoformat())
    _open_episode_query(sb).return_value = _result([ep])
    _conditional_update(sb).return_value = _result([_episode(state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=False)

    assert outcome == FrameOutcome("ignored", None, "ep-1")
    sb.episodes.insert.assert_not_called()
    sb.photos.update.assert_not_called()  # the non-food frame is not linked
    payloads = _episode_update_payloads(sb)
    assert payloads[0] == {"state": "closed", "closed_at": NOW.isoformat()}
    assert payloads[1] == {"frame_count": 3}  # recounted from photos


def test_handle_frame_non_food_with_fresh_episode_does_nothing(sb):
    _open_episode_query(sb).return_value = _result([_episode()])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=False)

    assert outcome == FrameOutcome("ignored", None, None)
    sb.episodes.update.assert_not_called()
    sb.episodes.insert.assert_not_called()
    sb.photos.update.assert_not_called()


def test_handle_frame_food_after_gap_closes_old_and_opens_new(sb):
    old = _episode(id="ep-old", last_food_at=(NOW - IDLE).isoformat())
    _open_episode_query(sb).return_value = _result([old])
    _conditional_update(sb).return_value = _result([_episode(id="ep-old", state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}])
    sb.episodes.insert.return_value.execute.return_value = _result([_episode(id="ep-new", frame_count=1)])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=True)

    assert outcome == FrameOutcome("opened", "ep-new", "ep-old")
    payloads = _episode_update_payloads(sb)
    assert payloads[0] == {"state": "closed", "closed_at": NOW.isoformat()}
    # The new frame was not attached to the old episode.
    assert not any("last_food_at" in p for p in payloads)
    inserted = sb.episodes.insert.call_args.args[0]
    assert inserted["state"] == "open"
    assert inserted["frame_count"] == 1
    assert _photo_update_payloads(sb) == [{"episode_id": "ep-new"}]


def test_handle_frame_when_close_lost_race_reports_no_closed_id(sb):
    old = _episode(id="ep-old", last_food_at=(NOW - IDLE).isoformat())
    _open_episode_query(sb).return_value = _result([old])
    _conditional_update(sb).return_value = _result([])  # someone else closed it
    sb.episodes.insert.return_value.execute.return_value = _result([_episode(id="ep-new", frame_count=1)])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=True)

    assert outcome == FrameOutcome("opened", "ep-new", None)
    sb.photos.select.assert_not_called()  # no recount when the close did not apply


# --- open_episode ---------------------------------------------------------------

def test_open_episode_recovers_from_unique_violation_by_attaching_to_winner(sb):
    sb.episodes.insert.return_value.execute.side_effect = APIError(
        {"code": "23505", "message": "dup", "hint": None, "details": None}
    )
    winner = _episode(id="ep-winner", frame_count=1, last_food_at=(NOW - timedelta(seconds=2)).isoformat())
    _open_episode_query(sb).return_value = _result([winner])
    _conditional_update(sb).return_value = _result([_episode(id="ep-winner", frame_count=2)])

    episode = open_episode(USER, PHOTO, NOW)

    assert episode["id"] == "ep-winner"
    assert episode["frame_count"] == 2
    assert _episode_update_payloads(sb) == [{"last_food_at": NOW.isoformat(), "frame_count": 2}]
    assert _photo_update_payloads(sb) == [{"episode_id": "ep-winner"}]


def test_open_episode_retries_once_when_winner_closed_before_attach(sb):
    dup = APIError({"code": "23505", "message": "dup", "hint": None, "details": None})
    sb.episodes.insert.return_value.execute.side_effect = [dup, _result([_episode(id="ep-retry", frame_count=1)])]
    _open_episode_query(sb).return_value = _result([_episode(id="ep-winner")])
    _conditional_update(sb).return_value = _result([])  # winner no longer open

    episode = open_episode(USER, PHOTO, NOW)

    assert episode["id"] == "ep-retry"
    assert sb.episodes.insert.call_count == 2
    assert _photo_update_payloads(sb) == [{"episode_id": "ep-retry"}]


def test_open_episode_retries_once_when_winner_vanished_before_refetch(sb):
    dup = APIError({"code": "23505", "message": "dup", "hint": None, "details": None})
    sb.episodes.insert.return_value.execute.side_effect = [dup, _result([_episode(id="ep-retry", frame_count=1)])]
    _open_episode_query(sb).return_value = _result([])

    episode = open_episode(USER, PHOTO, NOW)

    assert episode["id"] == "ep-retry"
    sb.episodes.update.assert_not_called()
    assert _photo_update_payloads(sb) == [{"episode_id": "ep-retry"}]


def test_open_episode_raises_after_second_lost_race_so_photo_is_marked_failed(sb):
    dup = APIError({"code": "23505", "message": "dup", "hint": None, "details": None})
    sb.episodes.insert.return_value.execute.side_effect = [dup, dup]
    _open_episode_query(sb).return_value = _result([_episode(id="ep-winner")])
    _conditional_update(sb).return_value = _result([])

    with pytest.raises(RuntimeError, match="episode attach race"):
        open_episode(USER, PHOTO, NOW)

    assert sb.episodes.insert.call_count == 2  # bounded: no third attempt
    sb.photos.update.assert_not_called()  # never linked to a closed episode


def test_open_episode_reraises_other_api_errors(sb):
    sb.episodes.insert.return_value.execute.side_effect = APIError(
        {"code": "23503", "message": "fk", "hint": None, "details": None}
    )
    with pytest.raises(APIError):
        open_episode(USER, PHOTO, NOW)
    sb.episodes.select.assert_not_called()


# --- attach_frame / close_episode --------------------------------------------------

def test_attach_frame_returns_none_and_leaves_photo_when_episode_not_open(sb):
    _conditional_update(sb).return_value = _result([])

    assert attach_frame(_episode(), PHOTO, NOW) is None
    sb.photos.update.assert_not_called()


def test_attach_frame_never_moves_last_food_at_backwards(sb):
    later = NOW + timedelta(minutes=2)
    ep = _episode(last_food_at=later.isoformat(), frame_count=1)
    _conditional_update(sb).return_value = _result([ep])

    attach_frame(ep, PHOTO, NOW)

    assert _episode_update_payloads(sb) == [{"last_food_at": later.isoformat(), "frame_count": 2}]


def test_close_episode_returns_none_when_conditional_update_matched_nothing(sb):
    _conditional_update(sb).return_value = _result([])

    assert close_episode("ep-1", NOW) is None
    assert _episode_update_payloads(sb) == [{"state": "closed", "closed_at": NOW.isoformat()}]
    sb.photos.select.assert_not_called()


def test_close_episode_recounts_frames_from_photos(sb):
    _conditional_update(sb).return_value = _result([_episode(state="closed", frame_count=9)])
    _photos_by_episode(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])

    closed = close_episode("ep-1", NOW)

    assert closed["state"] == "closed"
    assert closed["frame_count"] == 4
    assert _episode_update_payloads(sb)[1] == {"frame_count": 4}
    sb.photos.select.return_value.eq.assert_called_once_with("episode_id", "ep-1")


# --- finalize_episode -----------------------------------------------------------

def test_finalize_episode_noop_when_not_closed(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="open")])

    assert finalize_episode("ep-1") is None
    sb.episodes.update.assert_not_called()
    sb.photos.select.assert_not_called()


def test_finalize_episode_noop_when_missing(sb):
    _episode_by_id_query(sb).return_value = _result([])

    assert finalize_episode("ep-missing") is None
    sb.episodes.update.assert_not_called()


def test_finalize_episode_claims_by_conditional_attempts_bump_before_any_work(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=3, analysis_attempts=1)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=3, analysis_attempts=2)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}])
    _conditional_update(sb).return_value = _result([_episode(state="closed", sampled_photo_ids=["p1", "p2", "p3"])])

    finalize_episode("ep-1")

    payloads = _episode_update_payloads(sb)
    assert payloads[0] == {"analysis_attempts": 2}
    claim_chain = sb.episodes.update.return_value.eq.return_value.eq.return_value
    assert claim_chain.eq.call_args.args == ("analysis_attempts", 1)
    assert payloads[1] == {"sampled_photo_ids": ["p1", "p2", "p3"]}


def test_finalize_episode_second_worker_loses_claim_and_does_no_sampling_write(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=3, analysis_attempts=0)])
    _claim_update(sb).side_effect = [
        _result([_episode(state="closed", frame_count=3, analysis_attempts=1)]),
        _result([]),  # second caller: another worker already bumped attempts
    ]
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}])
    _conditional_update(sb).return_value = _result([_episode(state="closed", sampled_photo_ids=["p1", "p2", "p3"])])

    first = finalize_episode("ep-1")
    second = finalize_episode("ep-1")

    assert first is not None
    assert second is None
    sampling_writes = [p for p in _episode_update_payloads(sb) if "sampled_photo_ids" in p]
    assert len(sampling_writes) == 1
    assert sb.photos.select.call_count == 1  # photos read once, by the winner only


def test_finalize_episode_dismisses_below_min_frames_without_touching_photos(sb):
    _episode_by_id_query(sb).return_value = _result(
        [_episode(state="closed", frame_count=settings.episode_min_frames - 1)]
    )
    _claim_update(sb).return_value = _result(
        [_episode(state="closed", frame_count=settings.episode_min_frames - 1, analysis_attempts=1)]
    )
    _conditional_update(sb).return_value = _result([_episode(state="dismissed")])

    result = finalize_episode("ep-1")

    assert result["state"] == "dismissed"
    assert _episode_update_payloads(sb) == [{"analysis_attempts": 1}, {"state": "dismissed"}]
    update_chain = sb.episodes.update.return_value
    assert update_chain.eq.call_args.args == ("id", "ep-1")
    assert update_chain.eq.return_value.eq.call_args.args == ("state", "closed")
    sb.photos.select.assert_not_called()
    sb.photos.update.assert_not_called()


def test_finalize_episode_persists_sampled_ids_and_stays_closed_without_hook(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=3)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=3, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([
        {"id": "p1", "sharpness": 100.0},
        {"id": "p2", "sharpness": 90.0},
        {"id": "p3", "sharpness": 80.0},
    ])
    _conditional_update(sb).return_value = _result(
        [_episode(state="closed", frame_count=3, sampled_photo_ids=["p1", "p2", "p3"])]
    )

    result = finalize_episode("ep-1")

    assert result["state"] == "closed"
    assert _episode_update_payloads(sb) == [{"analysis_attempts": 1}, {"sampled_photo_ids": ["p1", "p2", "p3"]}]
    assert sb.episodes.update.return_value.eq.return_value.eq.call_args.args == ("state", "closed")


def test_finalize_episode_hands_closed_episode_to_run_analysis_hook(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=3)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=3, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}])
    persisted = _episode(state="closed", frame_count=3, sampled_photo_ids=["p1", "p2", "p3"])
    _conditional_update(sb).return_value = _result([persisted])
    hook = MagicMock(return_value={"id": "ep-1", "state": "analyzed"})

    result = finalize_episode("ep-1", run_analysis=hook)

    hook.assert_called_once_with(persisted)
    assert result == {"id": "ep-1", "state": "analyzed"}


def test_finalize_episode_returns_none_when_sampled_update_lost_race(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=3)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=3, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}])
    _conditional_update(sb).return_value = _result([])
    hook = MagicMock()

    assert finalize_episode("ep-1", run_analysis=hook) is None
    hook.assert_not_called()


# --- select_sampled_photos -------------------------------------------------------

def test_select_sampled_photos_drops_blurriest_but_keeps_first_and_last(sb):
    # 10 frames, k=7: drop int(10*0.3)=3 -> the three blurriest interior
    # frames go, even though the first and last frames are the blurriest.
    frames = [
        {"id": "p0", "sharpness": 1.0},    # first: kept regardless
        {"id": "p1", "sharpness": 50.0},
        {"id": "p2", "sharpness": 5.0},    # dropped
        {"id": "p3", "sharpness": 60.0},
        {"id": "p4", "sharpness": 4.0},    # dropped
        {"id": "p5", "sharpness": 70.0},
        {"id": "p6", "sharpness": None},   # missing score -> blurriest, dropped
        {"id": "p7", "sharpness": 80.0},
        {"id": "p8", "sharpness": 90.0},
        {"id": "p9", "sharpness": 2.0},    # last: kept regardless
    ]
    _photos_ordered(sb).return_value = _result(frames)

    picked = select_sampled_photos("ep-1", k=7)

    assert picked == ["p0", "p1", "p3", "p5", "p7", "p8", "p9"]
    sb.photos.select.return_value.eq.assert_called_once_with("episode_id", "ep-1")


def test_select_sampled_photos_never_drops_below_k_candidates(sb):
    # 8 frames, k=7: int(8*0.3)=2 would leave 6 < k, so only one is dropped.
    frames = [{"id": f"p{i}", "sharpness": float(i)} for i in range(8)]
    frames[3]["sharpness"] = 0.5   # blurriest interior
    frames[5]["sharpness"] = 0.7   # second blurriest — must survive
    _photos_ordered(sb).return_value = _result(frames)

    picked = select_sampled_photos("ep-1", k=7)

    assert len(picked) == 7
    assert "p3" not in picked
    assert "p5" in picked
    assert picked[0] == "p0" and picked[-1] == "p7"


def test_select_sampled_photos_samples_evenly_after_filter(sb):
    frames = [{"id": f"p{i}", "sharpness": 100.0} for i in range(20)]
    _photos_ordered(sb).return_value = _result(frames)

    picked = select_sampled_photos("ep-1", k=7)

    # 20 -> drop 6 interior -> 14 candidates -> 7 even picks incl. ends
    assert len(picked) == 7
    assert picked[0] == "p0" and picked[-1] == "p19"
    assert len(set(picked)) == 7


def test_select_sampled_photos_returns_all_when_few_frames(sb):
    _photos_ordered(sb).return_value = _result([{"id": "p0", "sharpness": 1.0}, {"id": "p1", "sharpness": 0.0}])

    assert select_sampled_photos("ep-1", k=7) == ["p0", "p1"]


# --- close_stale_episodes --------------------------------------------------------

def test_close_stale_episodes_closes_idle_and_lists_retries_under_three_attempts(sb):
    stale_query = sb.episodes.select.return_value.eq.return_value.lte.return_value.execute
    stale_query.return_value = _result([{"id": "ep-a", "last_food_at": (NOW - IDLE).isoformat()}])
    _conditional_update(sb).return_value = _result([_episode(id="ep-a", state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}])
    pending_query = sb.episodes.select.return_value.eq.return_value.lt.return_value.execute
    pending_query.return_value = _result([
        {"id": "ep-b", "analysis_attempts": 0},
        {"id": "ep-c", "analysis_attempts": 2},
        {"id": "ep-d", "analysis_attempts": 3},   # exhausted: skipped
        {"id": "ep-e", "analysis_attempts": 7},   # exhausted: skipped
        {"id": "ep-a", "analysis_attempts": 0},   # just closed above: not duplicated
    ])

    result = close_stale_episodes(NOW)

    assert result == {"closed": ["ep-a"], "retry": ["ep-b", "ep-c"]}
    assert _episode_update_payloads(sb)[0] == {"state": "closed", "closed_at": NOW.isoformat()}
    cutoff_call = sb.episodes.select.return_value.eq.return_value.lte.call_args
    assert cutoff_call.args == ("last_food_at", (NOW - IDLE).isoformat())
    lt_call = sb.episodes.select.return_value.eq.return_value.lt.call_args
    assert lt_call.args == ("analysis_attempts", episodes.MAX_ANALYSIS_ATTEMPTS)


def test_close_stale_episodes_skips_episode_another_worker_closed(sb):
    stale_query = sb.episodes.select.return_value.eq.return_value.lte.return_value.execute
    stale_query.return_value = _result([{"id": "ep-a"}])
    _conditional_update(sb).return_value = _result([])
    pending_query = sb.episodes.select.return_value.eq.return_value.lt.return_value.execute
    pending_query.return_value = _result([])

    assert close_stale_episodes(NOW) == {"closed": [], "retry": []}
