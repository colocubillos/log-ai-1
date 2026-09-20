"""scripts.eval_episodes: pure scoring helpers. No network, no DB."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.meal_state import DUPLICATE_WINDOW_MINUTES, PORTION_INCREASE_THRESHOLD
from scripts.eval_episodes import (
    aggregate,
    items_from_parsed,
    match_items,
    normalize_name,
    predict_logged,
    replay_legacy,
    score_episode,
    truth_from_confirmation,
)

T0 = datetime(2026, 9, 19, 12, 0, tzinfo=timezone.utc)


def _item(name, fraction=1.0, calories=100, brand=None, source="model"):
    return {
        "dish_name": name,
        "brand": brand,
        "source": source,
        "consumed_fraction": fraction,
        "nutrition_consumed": {"calories": calories},
    }


def _detection(name, portion=100, calories=100, brand=None, protein=5):
    return {
        "dish_name": name,
        "brand": brand,
        "portion_eaten_percent": portion,
        "calories": calories,
        "protein_g": protein,
        "confidence_percent": 90,
        "detection_method": "visual_estimate",
    }


# --- normalize_name ------------------------------------------------------------------

def test_normalize_name_lowercases_and_strips_punctuation():
    assert normalize_name("  Chicken, Rice & Beans!! ") == "chicken rice beans"


def test_normalize_name_collapses_whitespace_and_underscores():
    assert normalize_name("iced\t\tlatte_large") == "iced latte large"


def test_normalize_name_strips_leading_brand_word():
    assert normalize_name("Coca-Cola Zero", brand="Coca-Cola") == "zero"
    assert normalize_name("Starbucks Iced Latte", brand="starbucks") == "iced latte"


def test_normalize_name_keeps_name_that_is_only_the_brand():
    assert normalize_name("Oreo", brand="Oreo") == "oreo"


def test_normalize_name_ignores_brand_that_is_not_a_prefix():
    assert normalize_name("Iced Latte", brand="Starbucks") == "iced latte"


def test_normalize_name_handles_none():
    assert normalize_name(None) == ""
    assert normalize_name(None, brand="x") == ""


# --- match_items -----------------------------------------------------------------------

def test_match_items_exact_and_case_insensitive():
    pred = [_item("Iced Latte"), _item("Croissant")]
    truth = [_item("croissant"), _item("iced latte")]
    matches = match_items(pred, truth)
    assert [(m["pred_index"], m["truth_index"]) for m in matches] == [(0, 1), (1, 0)]
    assert all(m["score"] == 1.0 for m in matches)


def test_match_items_is_one_to_one_and_greedy_best_first():
    # Two preds resemble the same truth item; only the better one takes it.
    pred = [_item("chicken salad"), _item("chicken salad bowl"), _item("chicken")]
    truth = [_item("chicken salad")]
    matches = match_items(pred, truth)
    assert len(matches) == 1
    assert matches[0]["pred_index"] == 0
    assert matches[0]["truth_index"] == 0


def test_match_items_below_threshold_is_unmatched():
    pred = [_item("banana")]
    truth = [_item("steak frites")]
    assert match_items(pred, truth) == []
    assert match_items(pred, truth, threshold=0.0) != []


def test_match_items_fuzzy_match_above_threshold():
    pred = [_item("Greek yoghurt with honey")]
    truth = [_item("greek yogurt & honey")]
    matches = match_items(pred, truth)
    assert len(matches) == 1
    assert matches[0]["score"] >= 0.6


def test_match_items_empty_lists():
    assert match_items([], []) == []
    assert match_items([_item("x")], []) == []
    assert match_items([], [_item("x")]) == []


def test_match_items_uses_brand_stripping_on_both_sides():
    pred = [_item("Coca-Cola Zero", brand="Coca-Cola")]
    truth = [_item("Zero")]
    assert len(match_items(pred, truth)) == 1


# --- score_episode -----------------------------------------------------------------------

def test_score_episode_precision_recall_with_user_added_miss():
    truth = {
        "wearer_eating": True,
        "items": [
            _item("iced latte", fraction=0.8, calories=120),
            _item("croissant", fraction=1.0, calories=300),
            _item("banana", fraction=1.0, calories=105, source="user"),
        ],
    }
    pred = {
        "wearer_eating": True,
        "items": [
            _item("Iced Latte", fraction=0.5, calories=100),
            _item("croissant", fraction=1.0, calories=250),
            _item("water", fraction=0.3, calories=0),
        ],
    }
    s = score_episode(truth, pred)
    assert s["wearer_correct"] is True
    assert s["n_matched"] == 2
    assert s["precision"] == pytest.approx(2 / 3)
    assert s["recall"] == pytest.approx(2 / 3)  # the user-added banana is a miss
    assert s["n_truth_user_added"] == 1
    assert sorted(s["fraction_abs_errors"]) == pytest.approx([0.0, 0.3])
    assert sorted(s["calorie_abs_errors"]) == pytest.approx([20.0, 50.0])
    assert s["mae_fraction"] == pytest.approx(0.15)
    assert s["mae_calories"] == pytest.approx(35.0)
    # matches point at indexes in the ORIGINAL truth list
    assert {(m["pred_index"], m["truth_index"]) for m in s["matches"]} == {(0, 0), (1, 1)}


def test_score_episode_user_added_item_is_never_matched_even_if_named_alike():
    truth = {"wearer_eating": True, "items": [_item("banana", source="user")]}
    pred = {"wearer_eating": True, "items": [_item("banana")]}
    s = score_episode(truth, pred)
    assert s["n_matched"] == 0
    assert s["recall"] == 0.0
    assert s["precision"] == 0.0


def test_score_episode_both_empty():
    s = score_episode({"wearer_eating": False, "items": []}, {"wearer_eating": False, "items": []})
    assert s["precision"] == 1.0
    assert s["recall"] == 1.0
    assert s["wearer_correct"] is True
    assert s["mae_fraction"] is None
    assert s["mae_calories"] is None


def test_score_episode_pred_non_empty_truth_empty():
    s = score_episode({"wearer_eating": False, "items": []}, {"wearer_eating": True, "items": [_item("toast")]})
    assert s["precision"] == 0.0
    assert s["recall"] is None
    assert s["wearer_correct"] is False


def test_score_episode_pred_empty_truth_non_empty():
    s = score_episode({"wearer_eating": True, "items": [_item("toast")]}, {"wearer_eating": False, "items": []})
    assert s["precision"] is None
    assert s["recall"] == 0.0
    assert s["wearer_correct"] is False


def test_score_episode_wearer_undefined_when_truth_missing():
    s = score_episode({"wearer_eating": None, "items": []}, {"wearer_eating": True, "items": []})
    assert s["wearer_correct"] is None


# --- truth_from_confirmation --------------------------------------------------------------

def test_truth_confirmed_with_items_is_eating():
    truth = truth_from_confirmation(
        {"state": "confirmed"},
        {"final_items": [_item("toast")], "dismiss_reason": None},
    )
    assert truth["wearer_eating"] is True
    assert len(truth["items"]) == 1


def test_truth_confirmed_with_no_items_is_undefined():
    truth = truth_from_confirmation({"state": "confirmed"}, {"final_items": [], "dismiss_reason": None})
    assert truth["wearer_eating"] is None


def test_truth_dismissed_not_eating_is_false():
    truth = truth_from_confirmation({"state": "dismissed"}, {"final_items": [], "dismiss_reason": "not_eating"})
    assert truth["wearer_eating"] is False
    assert truth["items"] == []


@pytest.mark.parametrize("reason", ["duplicate", "false_positive", "other", None])
def test_truth_dismissed_other_reasons_are_excluded(reason):
    truth = truth_from_confirmation({"state": "dismissed"}, {"final_items": [], "dismiss_reason": reason})
    assert truth["wearer_eating"] is None
    assert truth["dismiss_reason"] == reason


# --- aggregate ------------------------------------------------------------------------------

def test_aggregate_means_f1_and_pooled_mae():
    scores = [
        {
            "wearer_correct": True, "precision": 1.0, "recall": 0.5,
            "fraction_abs_errors": [0.1, 0.3], "calorie_abs_errors": [10, 30],
            "n_pred": 2, "n_truth": 4,
        },
        {
            "wearer_correct": False, "precision": 0.5, "recall": 1.0,
            "fraction_abs_errors": [0.2], "calorie_abs_errors": [50],
            "n_pred": 2, "n_truth": 1,
        },
        {
            "wearer_correct": None, "precision": None, "recall": 0.0,
            "fraction_abs_errors": [], "calorie_abs_errors": [],
            "n_pred": 0, "n_truth": 1,
        },
    ]
    agg = aggregate(scores, costs=[0.01, None, 0.02])
    assert agg["n_episodes"] == 3
    assert agg["n_wearer_scored"] == 2
    assert agg["wearer_accuracy"] == pytest.approx(0.5)
    assert agg["mean_precision"] == pytest.approx(0.75)
    assert agg["mean_recall"] == pytest.approx(0.5)
    assert agg["f1"] == pytest.approx(2 * 0.75 * 0.5 / 1.25)
    assert agg["mae_fraction"] == pytest.approx(0.2)  # pooled over 3 pairs
    assert agg["mae_calories"] == pytest.approx(30.0)
    assert agg["n_matched_pairs"] == 3
    assert agg["n_truth_items"] == 6
    assert agg["n_pred_items"] == 4
    assert agg["total_cost_usd"] == pytest.approx(0.03)


def test_aggregate_empty():
    agg = aggregate([])
    assert agg["n_episodes"] == 0
    assert agg["wearer_accuracy"] is None
    assert agg["mean_precision"] is None
    assert agg["f1"] is None
    assert agg["mae_fraction"] is None
    assert agg["total_cost_usd"] is None


def test_aggregate_f1_none_when_both_means_zero():
    agg = aggregate([{"wearer_correct": None, "precision": 0.0, "recall": 0.0,
                      "fraction_abs_errors": [], "calorie_abs_errors": [], "n_pred": 1, "n_truth": 1}])
    assert agg["f1"] is None


# --- replay_legacy ---------------------------------------------------------------------------

def test_replay_legacy_same_dish_within_window_collapses():
    detections = [
        (T0, _detection("Iced Latte", portion=30, calories=60)),
        (T0 + timedelta(minutes=2), _detection("iced latte", portion=35, calories=70)),
        (T0 + timedelta(minutes=5), None),  # a frame with nothing detected
    ]
    items = replay_legacy(detections)
    assert len(items) == 1
    assert items[0]["dish_name"] == "Iced Latte"
    assert items[0]["consumed_fraction"] == pytest.approx(0.30)
    assert items[0]["nutrition_consumed"]["calories"] == 60  # 5-point bump is a duplicate


def test_replay_legacy_portion_increase_at_threshold_updates():
    detections = [
        (T0, _detection("toast", portion=20, calories=50, protein=2)),
        (T0 + timedelta(minutes=3), _detection("Toast", portion=20 + PORTION_INCREASE_THRESHOLD, calories=90, protein=4)),
    ]
    items = replay_legacy(detections)
    assert len(items) == 1
    assert items[0]["consumed_fraction"] == pytest.approx((20 + PORTION_INCREASE_THRESHOLD) / 100)
    assert items[0]["nutrition_consumed"]["calories"] == 90
    assert items[0]["nutrition_consumed"]["protein_g"] == 4


def test_replay_legacy_portion_decrease_is_ignored():
    detections = [
        (T0, _detection("toast", portion=80, calories=200)),
        (T0 + timedelta(minutes=1), _detection("toast", portion=20, calories=50)),
    ]
    items = replay_legacy(detections)
    assert len(items) == 1
    assert items[0]["consumed_fraction"] == pytest.approx(0.8)


def test_replay_legacy_different_dish_adds_item():
    detections = [
        (T0, _detection("toast", portion=50)),
        (T0 + timedelta(minutes=1), _detection("orange juice", portion=100, calories=110)),
    ]
    items = replay_legacy(detections)
    assert [i["dish_name"] for i in items] == ["toast", "orange juice"]
    assert items[1]["nutrition_consumed"]["calories"] == 110


def test_replay_legacy_same_dish_past_window_is_a_new_item():
    detections = [
        (T0, _detection("coffee", portion=50)),
        (T0 + timedelta(minutes=DUPLICATE_WINDOW_MINUTES + 1), _detection("coffee", portion=50)),
    ]
    assert len(replay_legacy(detections)) == 2


def test_replay_legacy_sorts_out_of_order_frames():
    later = (T0 + timedelta(minutes=2), _detection("toast", portion=20 + PORTION_INCREASE_THRESHOLD, calories=90))
    first = (T0, _detection("toast", portion=20, calories=50))
    items = replay_legacy([later, first])
    assert len(items) == 1
    assert items[0]["nutrition_consumed"]["calories"] == 90


def test_replay_legacy_empty_and_all_none():
    assert replay_legacy([]) == []
    assert replay_legacy([(T0, None), (T0 + timedelta(minutes=1), None)]) == []


# --- logged prediction shaping ----------------------------------------------------------------

def test_items_from_parsed_drops_evidence_and_keeps_scoring_fields():
    parsed = {
        "wearer_eating": True,
        "items": [{
            "dish_name": "Oat latte",
            "brand": None,
            "consumed_fraction": 0.75,
            "consumed_evidence": "cup emptied over frames 2-6",
            "nutrition_consumed": {"calories": 150, "protein_g": 5},
        }, "garbage"],
    }
    items = items_from_parsed(parsed)
    assert items == [{
        "dish_name": "Oat latte",
        "brand": None,
        "consumed_fraction": 0.75,
        "nutrition_consumed": {"calories": 150, "protein_g": 5},
    }]
    assert items_from_parsed(None) == []
    assert items_from_parsed({"items": "nope"}) == []


def test_predict_logged_missing_row_is_skipped():
    pred = predict_logged({"id": "ep"}, None)
    assert pred["skipped"] is True
    assert pred["error"] == "no_logged_analysis"
    assert pred["items"] == []


def test_predict_logged_reads_wearer_and_items():
    pred = predict_logged(
        {"id": "ep"},
        {"id": "an-1", "cost_usd": 0.012, "parsed": {"wearer_eating": False, "items": [{"dish_name": "x"}]}},
    )
    assert pred["wearer_eating"] is False
    assert pred["analysis_id"] == "an-1"
    assert pred["cost_usd"] == 0.012
    assert [i["dish_name"] for i in pred["items"]] == ["x"]


# --- CLI plumbing (no DB) -----------------------------------------------------------------------

def test_validate_args_rejects_conflicting_modes():
    from scripts.eval_episodes import build_parser, validate_args

    with pytest.raises(SystemExit):
        validate_args(build_parser().parse_args(["--from-logged", "--baseline", "legacy"]))
    with pytest.raises(SystemExit):
        validate_args(build_parser().parse_args(["--from-logged", "--persist"]))
    with pytest.raises(SystemExit):
        validate_args(build_parser().parse_args(["--since", "yesterday"]))
    validate_args(build_parser().parse_args(["--from-logged", "--since", "2026-09-01T00:00:00Z"]))


def test_render_table_has_rows_aggregate_and_anchoring_note():
    from scripts.eval_episodes import render_table

    truth = {"wearer_eating": True, "items": [_item("toast", calories=200)]}
    pred = {"wearer_eating": True, "items": [_item("Toast", fraction=0.5, calories=150)], "error": None}
    metrics = score_episode(truth, pred)
    matches = metrics.pop("matches")
    report = {
        "config": {"mode": "logged", "provider": "openai", "prompt_version": "ep-v1", "anchored": True},
        "aggregate": {**aggregate([{**metrics, "matches": matches}]), "n_skipped": 1},
        "episodes": [
            {
                "episode_id": "abcdef12-0000-0000-0000-000000000000",
                "opened_at": "2026-09-19T12:00:00+00:00",
                "truth": {"wearer_eating": True, "items": []},
                "pred": {"wearer_eating": True, "items": []},
                "matches": matches,
                "metrics": metrics,
            },
            {
                "episode_id": "deadbeef-0000-0000-0000-000000000000",
                "opened_at": "2026-09-18T12:00:00+00:00",
                "truth": {"wearer_eating": False, "items": []},
                "pred": {"wearer_eating": None, "items": [], "error": "no_logged_analysis"},
                "matches": [],
                "metrics": None,
            },
        ],
    }
    text = render_table(report)
    assert "NOTE: these are the primary provider's logged predictions" in text
    assert "abcdef12" in text and "2026-09-19" in text
    assert "deadbeef" in text and "skipped" in text and "no_logged_analysis" in text
    assert "ALL" in text and "wearer accuracy 100%" in text
    assert "MAE kcal 50" in text


# --- run() in logged mode against a fake client ------------------------------------------------

class _FakeQuery:
    """Records PostgREST-style filters and answers from an in-memory table."""

    def __init__(self, rows):
        self._rows = list(rows)

    def select(self, *_):
        return self

    def order(self, *_, **__):
        return self

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    def eq(self, col, val):
        self._rows = [r for r in self._rows if r.get(col) == val]
        return self

    def gte(self, col, val):
        self._rows = [r for r in self._rows if str(r.get(col)) >= str(val)]
        return self

    def in_(self, col, vals):
        vals = set(vals)
        self._rows = [r for r in self._rows if r.get(col) in vals]
        return self

    def execute(self):
        class _Res:
            pass
        res = _Res()
        res.data = list(self._rows)
        return res


class _FakeSupabase:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return _FakeQuery(self.tables.get(name, []))


def test_run_from_logged_end_to_end(tmp_path):
    from scripts.eval_episodes import build_parser, render_table, run

    ep_confirmed = "11111111-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    ep_not_eating = "22222222-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    ep_dup = "33333333-cccc-4ccc-8ccc-cccccccccccc"
    sb = _FakeSupabase({
        "episode_confirmations": [
            {"episode_id": ep_confirmed, "user_id": "u", "confirmed_at": "2026-09-19T13:00:00+00:00",
             "final_items": [_item("iced latte", 0.8, 120), _item("banana", 1.0, 105, source="user")],
             "dismiss_reason": None},
            {"episode_id": ep_not_eating, "user_id": "u", "confirmed_at": "2026-09-19T12:00:00+00:00",
             "final_items": [], "dismiss_reason": "not_eating"},
            {"episode_id": ep_dup, "user_id": "u", "confirmed_at": "2026-09-19T11:00:00+00:00",
             "final_items": [], "dismiss_reason": "duplicate"},
        ],
        "eating_episodes": [
            {"id": ep_confirmed, "state": "confirmed", "opened_at": "2026-09-19T12:30:00+00:00", "frame_count": 5},
            {"id": ep_not_eating, "state": "dismissed", "opened_at": "2026-09-19T11:30:00+00:00", "frame_count": 4},
            {"id": ep_dup, "state": "dismissed", "opened_at": "2026-09-19T10:30:00+00:00", "frame_count": 4},
        ],
        "episode_analyses": [
            # older row first: the newest parsed row must win
            {"id": "old", "episode_id": ep_confirmed, "provider": "gemini", "prompt_version": "ep-v1",
             "created_at": "2026-09-19T12:40:00+00:00", "parsed": {"wearer_eating": False, "items": []}},
            {"id": "new", "episode_id": ep_confirmed, "provider": "gemini", "prompt_version": "ep-v1",
             "created_at": "2026-09-19T12:41:00+00:00", "cost_usd": 0.02,
             "parsed": {"wearer_eating": True, "items": [
                 {"dish_name": "Iced Latte", "consumed_fraction": 0.6,
                  "consumed_evidence": "SECRET-EVIDENCE", "nutrition_consumed": {"calories": 100}}]}},
            {"id": "err", "episode_id": ep_not_eating, "provider": "gemini", "prompt_version": "ep-v1",
             "created_at": "2026-09-19T12:00:00+00:00", "parsed": None, "error": "ProviderTimeout"},
            {"id": "wrong-provider", "episode_id": ep_dup, "provider": "openai", "prompt_version": "ep-v1",
             "created_at": "2026-09-19T12:00:00+00:00", "parsed": {"wearer_eating": True, "items": []}},
        ],
    })
    args = build_parser().parse_args(["--from-logged", "--provider", "gemini"])
    # The rows above are pre-sorted newest-first as PostgREST would return them
    # for order(created_at, desc=True); reverse the analyses to mimic that.
    sb.tables["episode_analyses"].reverse()

    report = run(sb, args)

    assert report["config"]["mode"] == "logged"
    assert report["config"]["anchored"] is False  # gemini is the shadow
    by_id = {e["episode_id"]: e for e in report["episodes"]}
    assert by_id[ep_confirmed]["pred"]["analysis_id"] == "new"
    assert by_id[ep_confirmed]["metrics"]["recall"] == pytest.approx(0.5)
    assert by_id[ep_confirmed]["metrics"]["precision"] == 1.0
    assert by_id[ep_not_eating]["metrics"] is None
    assert by_id[ep_not_eating]["pred"]["error"] == "no_logged_analysis"
    assert by_id[ep_dup]["metrics"] is None
    agg = report["aggregate"]
    assert agg["n_episodes"] == 1 and agg["n_skipped"] == 2
    assert agg["wearer_accuracy"] == 1.0
    assert agg["total_cost_usd"] is None  # rerun only

    import json
    text = render_table(report) + json.dumps(report, default=str)
    assert "SECRET-EVIDENCE" not in text
