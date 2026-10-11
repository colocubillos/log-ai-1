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
from app.services.episode_analysis import (
    TIMEOUT_GRACE_SECONDS,
    PROMPT_VERSION,
    EpisodeAnalysis,
    ProviderUnavailable,
    ResponseTruncated,
)
from app.services.episodes import (
    FrameOutcome,
    attach_frame,
    close_episode,
    close_stale_episodes,
    finalize_episode,
    handle_frame,
    is_idle,
    is_over_cap,
    load_frames,
    open_episode,
    sample_indexes,
    select_sampled_photos,
)

USER = "user-1"
PHOTO = "photo-9"
NOW = datetime(2026, 9, 19, 12, 0, 0, tzinfo=timezone.utc)
IDLE = timedelta(minutes=settings.episode_idle_minutes)
CAP = timedelta(minutes=settings.episode_max_minutes)
IN_FLIGHT = timedelta(seconds=settings.analysis_timeout_seconds + TIMEOUT_GRACE_SECONDS + episodes.IN_FLIGHT_SLACK_SECONDS)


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
    """Per-table MagicMocks so eating_episodes, photos and episode_analyses
    chains are distinct. `storage` is the Storage bucket mock (download)."""
    episodes_tbl = MagicMock(name="eating_episodes")
    photos_tbl = MagicMock(name="photos")
    analyses_tbl = MagicMock(name="episode_analyses")
    tables = {"eating_episodes": episodes_tbl, "photos": photos_tbl, "episode_analyses": analyses_tbl}
    client = MagicMock()
    client.table.side_effect = lambda name: tables[name]
    bucket = client.storage.from_.return_value
    # Auto-log is covered against the recording fake in test_routers_episodes.
    with patch("app.services.episodes.get_supabase_client", return_value=client), \
            patch("app.services.episodes.log_episode_meal", return_value=None), \
            patch.object(settings, "analysis_providers", "openai,gemini"):
        yield SimpleNamespace(
            client=client, episodes=episodes_tbl, photos=photos_tbl, analyses=analyses_tbl, storage=bucket
        )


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


def _photos_by_ids(sb):
    # finalize_episode frame load: select("id, storage_path, created_at").in_("id", ids).execute()
    return sb.photos.select.return_value.in_.return_value.execute


def _analysis_inserts(sb) -> list[dict]:
    return [call.args[0] for call in sb.analyses.insert.call_args_list]


def _analysis(provider: str, **overrides) -> EpisodeAnalysis:
    fields = {
        "wearer_eating": True,
        "wearer_confidence": 0.85,
        "wearer_evidence": "hand from the bottom edge",
        "items": [],
        "episode_notes": "",
        "provider": provider,
        "model": "gpt-4o" if provider == "openai" else "gemini-2.5-pro",
        "prompt_version": PROMPT_VERSION,
        "raw_text": '{"wearer_eating": true}',
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        "latency_ms": 1234,
        "cost_usd": 0.000075,
    }
    fields.update(overrides)
    return EpisodeAnalysis(**fields)


def _runner(results: dict):
    """A run_analysis stub with analyze_all's shape that records its call."""
    return MagicMock(return_value=results)


ALL_FAILED = {"openai": RuntimeError("boom"), "gemini": ProviderUnavailable("no key")}


def _arm_analysis_stage(sb, photo_ids, sampled_row, analyzed_row=None, insert_ids=("an-openai", "an-gemini")):
    """Wire the photo-row lookup, storage downloads, analysis inserts and the
    two conditional updates (sampled_photo_ids, then closed -> analyzed)."""
    rows = [
        {"id": pid, "storage_path": f"{USER}/{pid}.webp", "created_at": (NOW + timedelta(seconds=i)).isoformat()}
        for i, pid in enumerate(photo_ids)
    ]
    _photos_by_ids(sb).return_value = _result(rows)
    sb.storage.download.side_effect = lambda path: f"bytes:{path}".encode()
    sb.analyses.insert.return_value.execute.side_effect = [_result([{"id": aid}]) for aid in insert_ids]
    updates = [_result([sampled_row])]
    if analyzed_row is not None:
        updates.append(_result([analyzed_row]))
    _conditional_update(sb).side_effect = updates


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


# --- is_over_cap ----------------------------------------------------------------

def test_is_over_cap_exactly_at_cap_is_over():
    ep = _episode(opened_at=(NOW - CAP).isoformat(), last_food_at=NOW.isoformat())
    assert is_over_cap(ep, NOW) is True


def test_is_over_cap_one_second_short_is_not_over_even_with_fresh_food():
    ep = _episode(opened_at=(NOW - CAP + timedelta(seconds=1)).isoformat(), last_food_at=NOW.isoformat())
    assert is_over_cap(ep, NOW) is False
    assert is_over_cap(ep, NOW, max_minutes=1) is True


def test_max_minutes_default_is_seventy_five():
    assert settings.episode_max_minutes == 75


# --- handle_frame ---------------------------------------------------------------

def test_handle_frame_food_frame_over_cap_closes_old_and_opens_new(sb):
    # Food never left the frame (last_food_at is fresh) but the episode has
    # been open for the whole cap: close it and start over with this frame.
    old = _episode(id="ep-old", opened_at=(NOW - CAP).isoformat(), last_food_at=(NOW - timedelta(seconds=30)).isoformat())
    _open_episode_query(sb).return_value = _result([old])
    _conditional_update(sb).return_value = _result([_episode(id="ep-old", state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": f"p{i}"} for i in range(40)])
    sb.episodes.insert.return_value.execute.return_value = _result([_episode(id="ep-new", frame_count=1)])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=True)

    assert outcome == FrameOutcome("opened", "ep-new", "ep-old")
    payloads = _episode_update_payloads(sb)
    assert payloads[0] == {"state": "closed", "closed_at": NOW.isoformat()}
    assert payloads[1] == {"frame_count": 40}
    assert not any("last_food_at" in p for p in payloads)  # never attached to the old one
    inserted = sb.episodes.insert.call_args.args[0]
    assert inserted["state"] == "open" and inserted["opened_at"] == NOW.isoformat()
    assert _photo_update_payloads(sb) == [{"episode_id": "ep-new"}]


def test_handle_frame_non_food_frame_over_cap_closes_old_and_opens_nothing(sb):
    old = _episode(id="ep-old", opened_at=(NOW - CAP - timedelta(minutes=5)).isoformat(), last_food_at=NOW.isoformat())
    _open_episode_query(sb).return_value = _result([old])
    _conditional_update(sb).return_value = _result([_episode(id="ep-old", state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=False)

    assert outcome == FrameOutcome("ignored", None, "ep-old")
    sb.episodes.insert.assert_not_called()
    sb.photos.update.assert_not_called()
    assert _episode_update_payloads(sb)[0] == {"state": "closed", "closed_at": NOW.isoformat()}


def test_handle_frame_under_cap_with_fresh_food_attaches(sb):
    ep = _episode(opened_at=(NOW - CAP + timedelta(minutes=1)).isoformat(), last_food_at=(NOW - timedelta(seconds=30)).isoformat(), frame_count=30)
    _open_episode_query(sb).return_value = _result([ep])
    _conditional_update(sb).return_value = _result([_episode(frame_count=31)])

    outcome = handle_frame(USER, PHOTO, NOW, food_positive=True)

    assert outcome == FrameOutcome("attached", "ep-1", None)
    sb.episodes.insert.assert_not_called()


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
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=2)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed", sampled_photo_ids=["p1", "p2", "p3", "p4"]))

    finalize_episode("ep-1", run_analysis=_runner(ALL_FAILED))

    payloads = _episode_update_payloads(sb)
    assert payloads[0] == {"analysis_attempts": 2}
    claim_chain = sb.episodes.update.return_value.eq.return_value.eq.return_value
    assert claim_chain.eq.call_args.args == ("analysis_attempts", 1)
    assert payloads[1] == {"sampled_photo_ids": ["p1", "p2", "p3", "p4"]}


def test_finalize_episode_second_worker_loses_claim_and_does_no_sampling_write(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=0)])
    _claim_update(sb).side_effect = [
        _result([_episode(state="closed", frame_count=4, analysis_attempts=1)]),
        _result([]),  # second caller: another worker already bumped attempts
    ]
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed", sampled_photo_ids=["p1", "p2", "p3", "p4"]))
    runner = _runner(ALL_FAILED)

    first = finalize_episode("ep-1", run_analysis=runner)
    second = finalize_episode("ep-1", run_analysis=runner)

    assert first is not None
    assert second is None
    sampling_writes = [p for p in _episode_update_payloads(sb) if "sampled_photo_ids" in p]
    assert len(sampling_writes) == 1
    runner.assert_called_once()  # analysis ran once, by the winner only
    assert _photos_ordered(sb).call_count == 1  # sampling read once, by the winner only


def test_min_frames_default_is_four():
    # A 2-frame "episode" is almost always a glance at food, not a meal; the
    # fixtures below use 4 frames because that is the smallest analyzable one.
    assert settings.episode_min_frames == 4


def test_finalize_episode_dismisses_below_min_frames_without_touching_photos(sb):
    assert settings.episode_min_frames - 1 == 3
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=3)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=3, analysis_attempts=1)])
    _conditional_update(sb).return_value = _result([_episode(state="dismissed")])

    result = finalize_episode("ep-1", run_analysis=MagicMock())

    assert result["state"] == "dismissed"
    assert _episode_update_payloads(sb) == [{"analysis_attempts": 1}, {"state": "dismissed"}]
    update_chain = sb.episodes.update.return_value
    assert update_chain.eq.call_args.args == ("id", "ep-1")
    assert update_chain.eq.return_value.eq.call_args.args == ("state", "closed")
    sb.photos.select.assert_not_called()
    sb.photos.update.assert_not_called()


def test_finalize_episode_persists_sampled_ids_then_loads_frames_and_runs_providers(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([
        {"id": "p1", "sharpness": 100.0},
        {"id": "p2", "sharpness": 90.0},
        {"id": "p3", "sharpness": 80.0},
        {"id": "p4", "sharpness": 70.0},
    ])
    sampled = _episode(state="closed", frame_count=4, sampled_photo_ids=["p1", "p2", "p3", "p4"])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], sampled, _episode(state="analyzed"))
    runner = _runner({"openai": _analysis("openai"), "gemini": _analysis("gemini")})

    result = finalize_episode("ep-1", run_analysis=runner)

    assert result["state"] == "analyzed"
    payloads = _episode_update_payloads(sb)
    assert payloads[0] == {"analysis_attempts": 1}
    assert payloads[1] == {"sampled_photo_ids": ["p1", "p2", "p3", "p4"]}
    # Only the sampled photos are fetched and downloaded, in order.
    sb.photos.select.return_value.in_.assert_called_once_with("id", ["p1", "p2", "p3", "p4"])
    sb.client.storage.from_.assert_called_with("meal-photos")
    assert [c.args[0] for c in sb.storage.download.call_args_list] == [
        f"{USER}/p1.webp", f"{USER}/p2.webp", f"{USER}/p3.webp", f"{USER}/p4.webp"
    ]
    frames, providers, total_frames, brand_hint = runner.call_args.args
    assert providers == ["openai", "gemini"]
    assert total_frames == 4
    assert [b for _, b in frames] == [f"bytes:{USER}/p1.webp".encode(), f"bytes:{USER}/p2.webp".encode(),
                                      f"bytes:{USER}/p3.webp".encode(), f"bytes:{USER}/p4.webp".encode()]
    assert [t for t, _ in frames] == [NOW + timedelta(seconds=i) for i in range(4)]


def test_finalize_episode_stores_one_analysis_row_per_provider_including_error_rows(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed"), _episode(state="analyzed"))
    ok = _analysis("openai", items=[{
        "dish_name": "Burrito", "nutrition_full_portion": {"calories": 400},
        "nutrition_consumed": {"calories": 200}, "consumed_fraction": 0.5,
    }])
    runner = _runner({"openai": ok, "gemini": ProviderUnavailable("GEMINI_API_KEY is not set")})

    finalize_episode("ep-1", run_analysis=runner)

    rows = _analysis_inserts(sb)
    assert [r["provider"] for r in rows] == ["openai", "gemini"]
    success, failure = rows
    assert success == {
        "episode_id": "ep-1",
        "provider": "openai",
        "model": "gpt-4o",
        "prompt_version": PROMPT_VERSION,
        "raw_response": {"text": '{"wearer_eating": true}', "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
        "parsed": ok.parsed(),
        "latency_ms": 1234,
        "cost_usd": 0.000075,
    }
    assert success["parsed"]["items"][0]["nutrition_consumed"]["calories"] == 200
    assert "error" not in success
    assert failure == {
        "episode_id": "ep-1",
        "provider": "gemini",
        "model": settings.gemini_episode_model,
        "prompt_version": PROMPT_VERSION,
        "raw_response": {"text": "", "usage": {}},
        "error": "ProviderUnavailable",   # the type only, never the message
    }
    assert "parsed" not in failure


def test_finalize_episode_error_row_keeps_raw_text_and_usage_from_parse_error(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed"), _episode(state="analyzed"))
    truncated = ResponseTruncated(
        "Gemini hit max_output_tokens",
        raw_text='{"wearer_eating": true, "items": [{"dish_na',
        usage={"prompt_tokens": 2000, "completion_tokens": 4096, "thoughts_tokens": 4000, "total_tokens": 6096},
    )
    runner = _runner({"openai": _analysis("openai"), "gemini": truncated})

    finalize_episode("ep-1", run_analysis=runner)

    _, gemini_row = _analysis_inserts(sb)
    assert gemini_row["error"] == "ResponseTruncated"
    assert gemini_row["raw_response"] == {
        "text": '{"wearer_eating": true, "items": [{"dish_na',
        "usage": {"prompt_tokens": 2000, "completion_tokens": 4096, "thoughts_tokens": 4000, "total_tokens": 6096},
    }
    assert "parsed" not in gemini_row


def test_finalize_episode_error_row_without_raw_text_stays_empty(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed"), _episode(state="analyzed"))
    runner = _runner({"openai": _analysis("openai"), "gemini": TimeoutError("slow")})

    finalize_episode("ep-1", run_analysis=runner)

    _, gemini_row = _analysis_inserts(sb)
    assert gemini_row["raw_response"] == {"text": "", "usage": {}}


def test_finalize_episode_primary_is_first_configured_provider(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed"), _episode(state="analyzed"))
    runner = _runner({
        "openai": _analysis("openai", wearer_eating=True, wearer_confidence=0.85),
        "gemini": _analysis("gemini", wearer_eating=False, wearer_confidence=0.2),
    })

    result = finalize_episode("ep-1", run_analysis=runner)

    assert result["state"] == "analyzed"
    assert _episode_update_payloads(sb)[2] == {
        "state": "analyzed",
        "wearer_eating": True,
        "wearer_confidence": 0.85,
        "primary_analysis_id": "an-openai",
    }
    update_chain = sb.episodes.update.return_value
    assert update_chain.eq.call_args.args == ("id", "ep-1")
    assert update_chain.eq.return_value.eq.call_args.args == ("state", "closed")


def test_finalize_episode_falls_back_to_second_provider_when_primary_fails(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed"), _episode(state="analyzed"))
    runner = _runner({
        "openai": TimeoutError("slow"),
        "gemini": _analysis("gemini", wearer_eating=False, wearer_confidence=0.3),
    })

    result = finalize_episode("ep-1", run_analysis=runner)

    assert result["state"] == "analyzed"
    rows = _analysis_inserts(sb)
    assert rows[0]["provider"] == "openai" and rows[0]["error"] == "TimeoutError"
    assert rows[1]["provider"] == "gemini" and "error" not in rows[1]
    assert _episode_update_payloads(sb)[2] == {
        "state": "analyzed",
        "wearer_eating": False,
        "wearer_confidence": 0.3,
        "primary_analysis_id": "an-gemini",
    }


def test_finalize_episode_stays_closed_when_every_provider_fails(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    sampled = _episode(state="closed", frame_count=4, sampled_photo_ids=["p1", "p2", "p3", "p4"], analysis_attempts=1)
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], sampled)

    result = finalize_episode("ep-1", run_analysis=_runner(ALL_FAILED))

    assert result["state"] == "closed"
    assert result["analysis_attempts"] == 1  # the claim's bump is what lets the cron retry
    # Error rows are still stored for both providers ...
    assert [(r["provider"], r["error"]) for r in _analysis_inserts(sb)] == [
        ("openai", "RuntimeError"), ("gemini", "ProviderUnavailable"),
    ]
    # ... but nothing moves the episode to analyzed.
    payloads = _episode_update_payloads(sb)
    assert payloads == [{"analysis_attempts": 1}, {"sampled_photo_ids": ["p1", "p2", "p3", "p4"]}]
    assert not any(p.get("state") == "analyzed" for p in payloads)


def test_finalize_episode_stays_closed_when_primary_row_insert_returns_no_id(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    sampled = _episode(state="closed", frame_count=4, sampled_photo_ids=["p1", "p2", "p3", "p4"])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], sampled)
    # Insert "succeeds" but returns no representation for the primary row.
    sb.analyses.insert.return_value.execute.side_effect = [_result([]), _result([{"id": "an-gemini"}])]
    runner = _runner({"openai": _analysis("openai"), "gemini": _analysis("gemini")})

    result = finalize_episode("ep-1", run_analysis=runner)

    assert result["state"] == "closed"
    assert len(_analysis_inserts(sb)) == 2
    payloads = _episode_update_payloads(sb)
    assert payloads == [{"analysis_attempts": 1}, {"sampled_photo_ids": ["p1", "p2", "p3", "p4"]}]
    assert not any("primary_analysis_id" in p for p in payloads)  # never analyzed without a primary id


def test_finalize_episode_skips_unknown_configured_provider(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed"), _episode(state="analyzed"))
    runner = _runner({"openai": _analysis("openai")})

    with patch.object(settings, "analysis_providers", "anthropic, openai"):
        result = finalize_episode("ep-1", run_analysis=runner)

    assert result["state"] == "analyzed"
    assert runner.call_args.args[1] == ["openai"]
    assert [r["provider"] for r in _analysis_inserts(sb)] == ["openai"]
    assert _episode_update_payloads(sb)[2]["primary_analysis_id"] == "an-openai"


def test_finalize_episode_returns_none_when_analyzed_update_lost_race(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _arm_analysis_stage(sb, ["p1", "p2", "p3", "p4"], _episode(state="closed"))
    _conditional_update(sb).side_effect = [_result([_episode(state="closed")]), _result([])]

    assert finalize_episode("ep-1", run_analysis=_runner({"openai": _analysis("openai")})) is None


def test_finalize_episode_returns_none_when_sampled_update_lost_race(sb):
    _episode_by_id_query(sb).return_value = _result([_episode(state="closed", frame_count=4)])
    _claim_update(sb).return_value = _result([_episode(state="closed", frame_count=4, analysis_attempts=1)])
    _photos_ordered(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}, {"id": "p4"}])
    _conditional_update(sb).return_value = _result([])
    hook = MagicMock()

    assert finalize_episode("ep-1", run_analysis=hook) is None
    hook.assert_not_called()


# --- load_frames ----------------------------------------------------------------

def test_load_frames_downloads_in_chronological_order(sb):
    rows = [
        {"id": "p3", "storage_path": "u/p3.webp", "created_at": (NOW + timedelta(seconds=20)).isoformat()},
        {"id": "p1", "storage_path": "u/p1.webp", "created_at": NOW.strftime("%Y-%m-%dT%H:%M:%SZ")},
        {"id": "p2", "storage_path": "u/p2.webp", "created_at": (NOW + timedelta(seconds=10)).isoformat()},
    ]
    sb.storage.download.side_effect = lambda path: path.encode()

    frames = load_frames(sb.client, rows)

    assert frames == [
        (NOW, b"u/p1.webp"),
        (NOW + timedelta(seconds=10), b"u/p2.webp"),
        (NOW + timedelta(seconds=20), b"u/p3.webp"),
    ]
    sb.client.storage.from_.assert_called_with("meal-photos")
    assert [c.args[0] for c in sb.storage.download.call_args_list] == ["u/p1.webp", "u/p2.webp", "u/p3.webp"]


def test_load_frames_empty():
    assert load_frames(MagicMock(), []) == []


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

def _open_queries(sb):
    # idle: select().eq(state).lte(last_food_at).execute()
    # cap:  select().eq(state).lte(opened_at).execute()   (same chain shape)
    return sb.episodes.select.return_value.eq.return_value.lte.return_value.execute


def _pending_query(sb):
    # select().eq(state).lt(analysis_attempts).execute()
    return sb.episodes.select.return_value.eq.return_value.lt.return_value.execute


def _pending_row(episode_id: str, attempts: int, touched: timedelta | None) -> dict:
    row = {"id": episode_id, "analysis_attempts": attempts}
    if touched is not None:
        row["updated_at"] = (NOW - touched).isoformat()
    return row


def test_close_stale_episodes_closes_idle_and_lists_retries_under_three_attempts(sb):
    _open_queries(sb).side_effect = [
        _result([{"id": "ep-a", "last_food_at": (NOW - IDLE).isoformat()}]),   # idle
        _result([]),                                                            # over cap
    ]
    _conditional_update(sb).return_value = _result([_episode(id="ep-a", state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": "p1"}, {"id": "p2"}])
    old = IN_FLIGHT + timedelta(minutes=1)
    _pending_query(sb).return_value = _result([
        _pending_row("ep-b", 0, old),
        _pending_row("ep-c", 2, None),          # no updated_at: eligible
        _pending_row("ep-d", 3, old),           # exhausted: skipped
        _pending_row("ep-e", 7, old),           # exhausted: skipped
        _pending_row("ep-a", 0, timedelta(0)),  # just closed above: not duplicated
    ])

    result = close_stale_episodes(NOW)

    assert result == {"closed": ["ep-a"], "retry": ["ep-b", "ep-c"]}
    assert _episode_update_payloads(sb)[0] == {"state": "closed", "closed_at": NOW.isoformat()}
    lte_calls = [c.args for c in sb.episodes.select.return_value.eq.return_value.lte.call_args_list]
    assert lte_calls == [
        ("last_food_at", (NOW - IDLE).isoformat()),
        ("opened_at", (NOW - CAP).isoformat()),
    ]
    lt_call = sb.episodes.select.return_value.eq.return_value.lt.call_args
    assert lt_call.args == ("analysis_attempts", episodes.MAX_ANALYSIS_ATTEMPTS)
    assert "updated_at" in sb.episodes.select.call_args_list[-1].args[0]


def test_close_stale_episodes_closes_over_cap_open_episode_with_fresh_food(sb):
    _open_queries(sb).side_effect = [
        _result([]),                                                                  # nothing idle
        _result([{"id": "ep-long", "opened_at": (NOW - CAP - timedelta(minutes=3)).isoformat()}]),
    ]
    _conditional_update(sb).return_value = _result([_episode(id="ep-long", state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": f"p{i}"} for i in range(50)])
    _pending_query(sb).return_value = _result([])

    result = close_stale_episodes(NOW)

    assert result == {"closed": ["ep-long"], "retry": []}
    assert _episode_update_payloads(sb) == [
        {"state": "closed", "closed_at": NOW.isoformat()},
        {"frame_count": 50},
    ]


def test_close_stale_episodes_closes_episode_that_is_both_idle_and_over_cap_once(sb):
    _open_queries(sb).side_effect = [
        _result([{"id": "ep-a"}]),
        _result([{"id": "ep-a"}, {"id": "ep-b"}]),
    ]
    _conditional_update(sb).return_value = _result([_episode(state="closed")])
    _photos_by_episode(sb).return_value = _result([{"id": "p1"}])
    _pending_query(sb).return_value = _result([])

    result = close_stale_episodes(NOW)

    assert result["closed"] == ["ep-a", "ep-b"]
    assert sum(1 for p in _episode_update_payloads(sb) if p.get("state") == "closed") == 2


def test_close_stale_episodes_excludes_closed_rows_touched_within_in_flight_window(sb):
    _open_queries(sb).return_value = _result([])
    _pending_query(sb).return_value = _result([
        _pending_row("ep-now", 1, timedelta(0)),                       # claimed this second
        _pending_row("ep-mid", 1, IN_FLIGHT - timedelta(seconds=1)),   # still inside the window
        _pending_row("ep-edge", 1, IN_FLIGHT),                         # exactly at the window: eligible
        _pending_row("ep-old", 1, IN_FLIGHT + timedelta(hours=1)),     # long abandoned
        _pending_row("ep-none", 0, None),                              # no updated_at: eligible
    ])

    result = close_stale_episodes(NOW)

    assert result == {"closed": [], "retry": ["ep-edge", "ep-old", "ep-none"]}


def test_close_stale_episodes_in_flight_window_tracks_analysis_timeout(sb):
    _open_queries(sb).return_value = _result([])
    with patch.object(settings, "analysis_timeout_seconds", 10):
        window = timedelta(seconds=10 + TIMEOUT_GRACE_SECONDS + episodes.IN_FLIGHT_SLACK_SECONDS)
        _pending_query(sb).return_value = _result([
            _pending_row("ep-in", 0, window - timedelta(seconds=1)),
            _pending_row("ep-out", 0, window),
        ])
        result = close_stale_episodes(NOW)
    assert result["retry"] == ["ep-out"]


def test_close_stale_episodes_skips_episode_another_worker_closed(sb):
    _open_queries(sb).return_value = _result([{"id": "ep-a"}])
    _conditional_update(sb).return_value = _result([])
    _pending_query(sb).return_value = _result([])

    assert close_stale_episodes(NOW) == {"closed": [], "retry": []}
