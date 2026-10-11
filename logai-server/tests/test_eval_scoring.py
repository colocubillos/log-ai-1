"""scripts.eval_episodes: pure scoring helpers. No network, no DB."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.episode_analysis import PROMPT_VERSION
from app.services.meal_state import DUPLICATE_WINDOW_MINUTES, PORTION_INCREASE_THRESHOLD
from scripts.eval_episodes import (
    aggregate,
    fraction_user_touched,
    items_from_parsed,
    match_items,
    normalize_name,
    predict_logged,
    replay_legacy,
    score_episode,
    select_logged_row,
    truth_from_confirmation,
)

T0 = datetime(2026, 9, 19, 12, 0, tzinfo=timezone.utc)


def _item(name, fraction=1.0, calories=100, brand=None, source="model", model_fraction="unset"):
    item = {
        "dish_name": name,
        "brand": brand,
        "source": source,
        "consumed_fraction": fraction,
        "nutrition_consumed": {"calories": calories},
    }
    if model_fraction != "unset":
        item["model_consumed_fraction"] = model_fraction
    return item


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


def test_match_items_identical_names_match_when_only_one_side_has_brand():
    # Providers populate `brand` differently; one-sided stripping must not
    # turn "coca cola zero" vs "zero" (ratio 0.44) into a miss.
    pred = [_item("Coca-Cola Zero", brand="Coca-Cola")]
    truth = [_item("Coca-Cola Zero", brand=None)]
    matches = match_items(pred, truth)
    assert len(matches) == 1
    assert matches[0]["score"] == 1.0
    assert len(match_items(truth, pred)) == 1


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
    assert s["kcal_agreement_mae"] == pytest.approx(35.0)
    assert "mae_calories" not in s
    # matches point at indexes in the ORIGINAL truth list
    assert {(m["pred_index"], m["truth_index"]) for m in s["matches"]} == {(0, 0), (1, 1)}
    # no model_consumed_fraction on these truth items: the flag is undefined, not False
    assert [m["fraction_user_touched"] for m in s["matches"]] == [None, None]
    assert s["n_user_touched_fractions"] == 0


def test_fraction_user_touched_only_when_off_the_snapped_step():
    assert fraction_user_touched(_item("x", fraction=0.5, model_fraction=0.62)) is False   # accepted the snap
    assert fraction_user_touched(_item("x", fraction=0.75, model_fraction=0.62)) is True   # moved one step up
    assert fraction_user_touched(_item("x", fraction=0.0, model_fraction=0.125)) is False  # tie snaps low
    assert fraction_user_touched(_item("x", fraction=0.25, model_fraction=0.125)) is True
    assert fraction_user_touched(_item("x", fraction=1.0, model_fraction=1.0)) is False
    # Undefined when the truth item never had a model fraction (user-added / legacy rows).
    assert fraction_user_touched(_item("x", fraction=1.0)) is None
    assert fraction_user_touched(_item("x", fraction=1.0, model_fraction=None)) is None
    assert fraction_user_touched(_item("x", fraction=1.0, model_fraction="lots")) is None


def test_score_episode_counts_user_touched_fractions_per_matched_pair():
    truth = {
        "wearer_eating": True,
        "items": [
            _item("latte", fraction=0.5, model_fraction=0.62),          # accepted the snapped 0.5
            _item("croissant", fraction=1.0, model_fraction=0.4),       # moved 0.5 -> 1.0
            _item("banana", fraction=1.0, source="user", model_fraction=None),
            _item("water", fraction=0.25, model_fraction=0.9),          # moved 1.0 -> 0.25, but unmatched
        ],
    }
    pred = {"wearer_eating": True, "items": [_item("latte", 0.5), _item("croissant", 0.5)]}
    s = score_episode(truth, pred)
    by_truth = {m["truth_index"]: m["fraction_user_touched"] for m in s["matches"]}
    assert by_truth == {0: False, 1: True}
    assert s["n_user_touched_fractions"] == 1   # only matched pairs count


def test_score_episode_user_added_item_is_never_matched_even_if_named_alike():
    truth = {"wearer_eating": True, "items": [_item("banana", source="user")]}
    pred = {"wearer_eating": True, "items": [_item("banana")]}
    s = score_episode(truth, pred)
    assert s["n_matched"] == 0
    assert s["recall"] == 0.0
    assert s["precision"] == 0.0


def test_score_episode_both_empty_is_excluded_from_item_metrics():
    s = score_episode({"wearer_eating": False, "items": []}, {"wearer_eating": False, "items": []})
    assert s["item_status"] == "both_empty"
    assert s["precision"] is None  # credited via wearer accuracy, not a free 1.0
    assert s["recall"] is None
    assert s["wearer_correct"] is True
    assert s["n_pred"] == 0 and s["n_truth"] == 0 and s["n_matched"] == 0
    assert s["mae_fraction"] is None
    assert s["kcal_agreement_mae"] is None
    assert s["n_user_touched_fractions"] == 0


def test_score_episode_truth_items_undefined():
    truth = truth_from_confirmation({"state": "dismissed"}, {"final_items": [], "dismiss_reason": "duplicate"})
    s = score_episode(truth, {"wearer_eating": True, "items": [_item("toast")]})
    assert s["item_status"] == "truth_items_undefined"
    assert s["precision"] is None and s["recall"] is None
    assert s["n_pred"] is None and s["n_truth"] is None and s["n_matched"] is None
    assert s["matches"] == []
    assert s["wearer_correct"] is None


def test_score_episode_scored_status():
    s = score_episode({"wearer_eating": True, "items": [_item("toast")]}, {"wearer_eating": True, "items": [_item("toast")]})
    assert s["item_status"] == "scored"
    assert s["precision"] == 1.0 and s["recall"] == 1.0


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


def test_truth_dismissed_not_eating_is_false_with_empty_items():
    truth = truth_from_confirmation({"state": "dismissed"}, {"final_items": [], "dismiss_reason": "not_eating"})
    assert truth["wearer_eating"] is False
    assert truth["items"] == []  # nothing eaten => predicting nothing is correct


@pytest.mark.parametrize("reason", ["duplicate", "false_positive", "other", None])
def test_truth_dismissed_other_reasons_have_unknown_items(reason):
    truth = truth_from_confirmation({"state": "dismissed"}, {"final_items": [], "dismiss_reason": reason})
    assert truth["wearer_eating"] is None
    assert truth["items"] is None  # unknown, not absent
    assert truth["dismiss_reason"] == reason


# --- aggregate ------------------------------------------------------------------------------

def test_aggregate_means_f1_micro_and_pooled_mae():
    scores = [
        {
            "wearer_correct": True, "item_status": "scored", "precision": 1.0, "recall": 0.5,
            "fraction_abs_errors": [0.1, 0.3], "calorie_abs_errors": [10, 30],
            "n_pred": 2, "n_truth": 4, "n_matched": 2, "n_user_touched_fractions": 2,
        },
        {
            "wearer_correct": False, "item_status": "scored", "precision": 0.5, "recall": 1.0,
            "fraction_abs_errors": [0.2], "calorie_abs_errors": [50],
            "n_pred": 2, "n_truth": 1, "n_matched": 1, "n_user_touched_fractions": 1,
        },
        {
            "wearer_correct": None, "item_status": "scored", "precision": None, "recall": 0.0,
            "fraction_abs_errors": [], "calorie_abs_errors": [],
            "n_pred": 0, "n_truth": 1, "n_matched": 0,
        },
        {  # both empty: wearer credit only
            "wearer_correct": True, "item_status": "both_empty", "precision": None, "recall": None,
            "fraction_abs_errors": [], "calorie_abs_errors": [],
            "n_pred": 0, "n_truth": 0, "n_matched": 0,
        },
        {  # duplicate dismissal: items unknown, must not touch any item count
            "wearer_correct": None, "item_status": "truth_items_undefined", "precision": None, "recall": None,
            "fraction_abs_errors": [], "calorie_abs_errors": [],
            "n_pred": None, "n_truth": None, "n_matched": None,
        },
    ]
    agg = aggregate(scores, costs=[0.01, None, 0.02, None, None])
    assert agg["n_episodes"] == 5
    assert agg["n_wearer_scored"] == 3
    assert agg["n_items_scored"] == 3
    assert agg["n_items_undefined"] == 1
    assert agg["wearer_accuracy"] == pytest.approx(2 / 3)
    assert agg["mean_precision"] == pytest.approx(0.75)
    assert agg["mean_recall"] == pytest.approx(0.5)
    assert agg["f1"] == pytest.approx(2 * 0.75 * 0.5 / 1.25)
    assert agg["n_matched_items"] == 3
    assert agg["n_pred_items"] == 4
    assert agg["n_truth_items"] == 6
    assert agg["micro_precision"] == pytest.approx(3 / 4)
    assert agg["micro_recall"] == pytest.approx(3 / 6)
    assert agg["micro_f1"] == pytest.approx(2 * 0.75 * 0.5 / 1.25)
    assert agg["mae_fraction"] == pytest.approx(0.2)  # pooled over 3 pairs
    assert agg["kcal_agreement_mae"] == pytest.approx(30.0)
    assert "mae_calories" not in agg
    assert agg["n_matched_pairs"] == 3
    assert agg["n_user_touched_fractions"] == 3
    assert agg["total_cost_usd"] == pytest.approx(0.03)


def test_aggregate_predict_nothing_does_not_earn_precision():
    # A model that outputs no items: not_eating episodes are both-empty,
    # eating episodes are recall 0. Mean and micro precision must be
    # undefined, never 1.0.
    truths = [
        truth_from_confirmation({"state": "dismissed"}, {"final_items": [], "dismiss_reason": "not_eating"}),
        truth_from_confirmation({"state": "confirmed"}, {"final_items": [_item("toast")], "dismiss_reason": None}),
    ]
    scores = [score_episode(t, {"wearer_eating": False, "items": []}) for t in truths]
    agg = aggregate(scores)
    assert agg["mean_precision"] is None
    assert agg["micro_precision"] is None
    assert agg["mean_recall"] == 0.0
    assert agg["micro_recall"] == 0.0
    assert agg["wearer_accuracy"] == pytest.approx(0.5)


def test_aggregate_empty():
    agg = aggregate([])
    assert agg["n_episodes"] == 0
    assert agg["wearer_accuracy"] is None
    assert agg["mean_precision"] is None
    assert agg["f1"] is None
    assert agg["mae_fraction"] is None
    assert agg["micro_precision"] is None
    assert agg["micro_f1"] is None
    assert agg["total_cost_usd"] is None


def test_aggregate_f1_none_when_both_means_zero():
    agg = aggregate([{"wearer_correct": None, "item_status": "scored", "precision": 0.0, "recall": 0.0,
                      "fraction_abs_errors": [], "calorie_abs_errors": [], "n_pred": 1, "n_truth": 1, "n_matched": 0}])
    assert agg["f1"] is None
    assert agg["micro_f1"] is None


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


def test_replay_legacy_equal_timestamps_do_not_crash():
    # photos.created_at is transaction time, so ties are common; a bare
    # tuple sort would try to compare the detection dicts and raise.
    detections = [
        (T0, _detection("toast", portion=50)),
        (T0, _detection("orange juice", portion=100)),
        (T0, None),
        (T0, _detection("toast", portion=50)),
    ]
    items = replay_legacy(detections)
    assert sorted(i["dish_name"] for i in items) == ["orange juice", "toast"]


def test_replay_legacy_sanitizes_garbage_detections():
    detections = [
        (T0, {"dish_name": None, "portion_eaten_percent": "abc", "calories": "lots"}),
    ]
    items = replay_legacy(detections)
    assert len(items) == 1
    assert items[0]["dish_name"] == "unknown"
    assert items[0]["consumed_fraction"] == 1.0  # "abc" -> default 100
    assert items[0]["nutrition_consumed"]["calories"] == 0


def test_replay_legacy_sanitized_name_drives_dedup():
    detections = [
        (T0, {"dish_name": "  Toast ", "portion_eaten_percent": 20}),
        (T0 + timedelta(minutes=1), {"dish_name": None, "portion_eaten_percent": 20}),
        (T0 + timedelta(minutes=2), {"dish_name": "unknown", "portion_eaten_percent": 90}),
    ]
    items = replay_legacy(detections)
    assert [i["dish_name"] for i in items] == ["Toast", "unknown"]
    assert items[1]["consumed_fraction"] == pytest.approx(0.9)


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
    pred = predict_logged({"id": "ep"}, {"analysis_id": None}, None)
    assert pred["skipped"] is True
    assert pred["error"] == "no_logged_analysis"
    assert pred["items"] == []
    assert pred["anchored"] is False


def test_predict_logged_reads_wearer_and_items_and_marks_anchored():
    row = {"id": "an-1", "cost_usd": 0.012, "parsed": {"wearer_eating": False, "items": [{"dish_name": "x"}]}}
    pred = predict_logged({"id": "ep", "primary_analysis_id": "an-1"}, {"analysis_id": "an-1"}, [row])
    assert pred["wearer_eating"] is False
    assert pred["analysis_id"] == "an-1"
    assert pred["cost_usd"] == 0.012
    assert pred["anchored"] is True
    assert [i["dish_name"] for i in pred["items"]] == ["x"]

    shadow = predict_logged({"id": "ep", "primary_analysis_id": "other"}, {"analysis_id": "other"}, [row])
    assert shadow["analysis_id"] == "an-1"
    assert shadow["anchored"] is False


def test_select_logged_row_prefers_confirmed_then_primary_then_newest():
    newest = {"id": "persisted-rerun", "created_at": "2026-09-21"}
    primary = {"id": "primary", "created_at": "2026-09-19"}
    confirmed = {"id": "confirmed", "created_at": "2026-09-18"}
    rows = [newest, primary, confirmed]  # newest first, as fetch_logged_analyses returns

    assert select_logged_row(rows, "confirmed", "primary") is confirmed
    assert select_logged_row(rows, "not-in-this-provider", "primary") is primary
    assert select_logged_row(rows, None, None) is newest
    assert select_logged_row(rows, "missing", "missing") is newest
    assert select_logged_row([], "confirmed", "primary") is None


# --- CLI plumbing (no DB) -----------------------------------------------------------------------

def test_validate_args_rejects_conflicting_modes():
    from scripts.eval_episodes import build_parser, validate_args

    with pytest.raises(SystemExit):
        validate_args(build_parser().parse_args(["--from-logged", "--baseline", "legacy"]))
    with pytest.raises(SystemExit):
        validate_args(build_parser().parse_args(["--from-logged", "--persist"]))
    with pytest.raises(SystemExit):
        validate_args(build_parser().parse_args(["--since", "yesterday"]))
    with pytest.raises(SystemExit):
        validate_args(build_parser().parse_args(["--baseline", "legacy", "--provider", "gemini"]))
    validate_args(build_parser().parse_args(["--baseline", "legacy"]))
    validate_args(build_parser().parse_args(["--from-logged", "--since", "2026-09-01T00:00:00Z"]))


def test_validate_args_warns_when_rerun_prompt_version_differs(capsys):
    from scripts.eval_episodes import build_parser, validate_args

    validate_args(build_parser().parse_args(["--prompt-version", "ep-v0"]))
    assert "ep-v0" in capsys.readouterr().err
    validate_args(build_parser().parse_args(["--from-logged", "--prompt-version", "ep-v0"]))
    assert capsys.readouterr().err == ""


def test_render_table_has_rows_aggregate_and_anchoring_note():
    from scripts.eval_episodes import render_table

    truth = {"wearer_eating": True, "items": [_item("toast", calories=200)]}
    pred = {"wearer_eating": True, "items": [_item("Toast", fraction=0.5, calories=150)], "error": None}
    metrics = score_episode(truth, pred)
    matches = metrics.pop("matches")
    undefined = score_episode(
        truth_from_confirmation({"state": "dismissed"}, {"final_items": [], "dismiss_reason": "duplicate"}),
        {"wearer_eating": True, "items": [_item("x")]},
    )
    undefined.pop("matches")
    agg = aggregate([{**metrics, "matches": matches}, undefined])
    report = {
        "config": {"mode": "logged", "provider": "openai", "prompt_version": PROMPT_VERSION, "anchored": True},
        "aggregate": {**agg, "n_skipped": 1, "n_anchored": 1},
        "episodes": [
            {
                "episode_id": "abcdef12-0000-0000-0000-000000000000",
                "opened_at": "2026-09-19T12:00:00+00:00",
                "truth": {"wearer_eating": True, "items": []},
                "pred": {"wearer_eating": True, "items": [], "anchored": True},
                "matches": matches,
                "metrics": metrics,
            },
            {
                "episode_id": "deadbeef-0000-0000-0000-000000000000",
                "opened_at": "2026-09-18T12:00:00+00:00",
                "truth": {"wearer_eating": False, "items": []},
                "pred": {"wearer_eating": None, "items": [], "error": "no_logged_analysis", "anchored": False},
                "matches": [],
                "metrics": None,
            },
            {
                "episode_id": "cafe0000-0000-0000-0000-000000000000",
                "opened_at": "2026-09-17T12:00:00+00:00",
                "truth": {"wearer_eating": None, "items": None, "dismiss_reason": "duplicate"},
                "pred": {"wearer_eating": True, "items": [{"dish_name": "x"}], "anchored": False},
                "matches": [],
                "metrics": undefined,
            },
        ],
    }
    text = render_table(report)
    assert "NOTE: 1 episode(s) marked A" in text
    rows = {line[:8]: line for line in text.splitlines()}
    assert rows["abcdef12"].split()[:5] == ["abcdef12", "2026-09-19", "Y", "Y", "A"]
    assert rows["deadbeef"].split()[:4] == ["deadbeef", "2026-09-18", "N", "-"]
    assert "skipped" in rows["deadbeef"] and "no_logged_analysis" in rows["deadbeef"]
    assert rows["cafe0000"].split()[:4] == ["cafe0000", "2026-09-17", "-", "Y"]
    assert "1/-" in rows["cafe0000"] and "truth_items_undefined" in rows["cafe0000"]
    assert "ALL" in text and "wearer accuracy 100%" in text
    assert "micro P 1.00 R 1.00 F1 1.00 (1 matched / 1 pred / 1 truth items)" in text
    # kcal agreement is a table column, not a headline: it is not ground truth.
    assert "kcalΔ" in text.splitlines()[3]
    assert "MAE kcal" not in text and "MAEkc" not in text
    assert rows["abcdef12"].split()[8] == "50"   # the kcalΔ cell (after episode date truth pred A P R MAEfr)
    assert "over 1 matched pairs, user-touched fractions 0 |" in text
    assert "truth-undefined 1" in text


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


def _logged_tables(prompt_version: str) -> dict:
    ep_confirmed = "11111111-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    ep_not_eating = "22222222-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    ep_dup = "33333333-cccc-4ccc-8ccc-cccccccccccc"
    return {
        "episode_confirmations": [
            {"episode_id": ep_confirmed, "user_id": "u", "confirmed_at": "2026-09-19T13:00:00+00:00",
             "analysis_id": "seen",
             "final_items": [_item("iced latte", 0.75, 120, model_fraction=0.6),
                             _item("banana", 1.0, 105, source="user", model_fraction=None)],
             "dismiss_reason": None},
            {"episode_id": ep_not_eating, "user_id": "u", "confirmed_at": "2026-09-19T12:00:00+00:00",
             "final_items": [], "dismiss_reason": "not_eating"},
            {"episode_id": ep_dup, "user_id": "u", "confirmed_at": "2026-09-19T11:00:00+00:00",
             "final_items": [], "dismiss_reason": "duplicate"},
        ],
        "eating_episodes": [
            {"id": ep_confirmed, "state": "confirmed", "opened_at": "2026-09-19T12:30:00+00:00", "frame_count": 5,
             "primary_analysis_id": "seen"},
            {"id": ep_not_eating, "state": "dismissed", "opened_at": "2026-09-19T11:30:00+00:00", "frame_count": 4},
            {"id": ep_dup, "state": "dismissed", "opened_at": "2026-09-19T10:30:00+00:00", "frame_count": 4},
        ],
        "episode_analyses": [
            # the row the wearer confirmed from, then a newer --persist rerun
            # that must NOT displace it
            {"id": "seen", "episode_id": ep_confirmed, "provider": "gemini", "prompt_version": prompt_version,
             "created_at": "2026-09-19T12:41:00+00:00", "cost_usd": 0.02,
             "parsed": {"wearer_eating": True, "items": [
                 {"dish_name": "Iced Latte", "consumed_fraction": 0.6,
                  "consumed_evidence": "SECRET-EVIDENCE", "nutrition_consumed": {"calories": 100}}]}},
            {"id": "persisted-later", "episode_id": ep_confirmed, "provider": "gemini", "prompt_version": prompt_version,
             "created_at": "2026-09-20T09:00:00+00:00", "parsed": {"wearer_eating": False, "items": []}},
            {"id": "err", "episode_id": ep_not_eating, "provider": "gemini", "prompt_version": prompt_version,
             "created_at": "2026-09-19T12:00:00+00:00", "parsed": None, "error": "ProviderTimeout"},
            {"id": "wrong-provider", "episode_id": ep_dup, "provider": "openai", "prompt_version": prompt_version,
             "created_at": "2026-09-19T12:00:00+00:00", "parsed": {"wearer_eating": True, "items": []}},
        ],
    }


def test_run_from_logged_end_to_end(tmp_path):
    from scripts.eval_episodes import build_parser, render_table, run

    ep_confirmed = "11111111-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    ep_not_eating = "22222222-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    ep_dup = "33333333-cccc-4ccc-8ccc-cccccccccccc"
    sb = _FakeSupabase(_logged_tables(PROMPT_VERSION))
    args = build_parser().parse_args(["--from-logged", "--provider", "gemini"])

    report = run(sb, args)

    assert report["config"]["mode"] == "logged"
    assert report["config"]["anchored"] is True  # per-episode, not per-provider
    by_id = {e["episode_id"]: e for e in report["episodes"]}
    assert by_id[ep_confirmed]["pred"]["analysis_id"] == "seen"
    assert by_id[ep_confirmed]["pred"]["anchored"] is True
    assert by_id[ep_confirmed]["metrics"]["recall"] == pytest.approx(0.5)
    assert by_id[ep_confirmed]["metrics"]["precision"] == 1.0
    assert by_id[ep_not_eating]["metrics"] is None
    assert by_id[ep_not_eating]["pred"]["error"] == "no_logged_analysis"
    assert by_id[ep_not_eating]["pred"]["anchored"] is False
    assert by_id[ep_dup]["metrics"] is None
    assert by_id[ep_dup]["truth"]["items"] is None
    agg = report["aggregate"]
    assert agg["n_episodes"] == 1 and agg["n_skipped"] == 2 and agg["n_anchored"] == 1
    assert agg["wearer_accuracy"] == 1.0
    assert agg["micro_precision"] == 1.0 and agg["micro_recall"] == 0.5
    assert agg["total_cost_usd"] is None  # rerun only
    # 0.6 snaps to 0.5 in the cart; the wearer confirmed 0.75 -> touched.
    assert by_id[ep_confirmed]["matches"][0]["fraction_user_touched"] is True
    assert agg["n_user_touched_fractions"] == 1
    assert "kcal_agreement_mae" in agg and "mae_calories" not in agg
    assert by_id[ep_confirmed]["truth"]["items"][0]["model_consumed_fraction"] == 0.6

    import json
    text = render_table(report) + json.dumps(report, default=str)
    assert "SECRET-EVIDENCE" not in text


def test_prompt_version_is_bumped_and_is_the_cli_default():
    from scripts.eval_episodes import build_parser

    assert PROMPT_VERSION == "ep-v1.2"
    assert build_parser().parse_args(["--from-logged"]).prompt_version == PROMPT_VERSION


def test_from_logged_rows_written_under_an_older_prompt_need_explicit_version():
    """Rows stored before the ep-v1.1 bump carry ep-v1; the default (current)
    version skips them and --prompt-version ep-v1 finds them again."""
    from scripts.eval_episodes import build_parser, run

    ep_confirmed = "11111111-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    sb = _FakeSupabase(_logged_tables("ep-v1"))

    default = run(sb, build_parser().parse_args(["--from-logged", "--provider", "gemini"]))
    by_id = {e["episode_id"]: e for e in default["episodes"]}
    assert by_id[ep_confirmed]["pred"]["error"] == "no_logged_analysis"
    assert default["config"]["prompt_version"] == PROMPT_VERSION
    assert default["aggregate"]["n_skipped"] == 3

    pinned = run(sb, build_parser().parse_args(["--from-logged", "--provider", "gemini", "--prompt-version", "ep-v1"]))
    by_id = {e["episode_id"]: e for e in pinned["episodes"]}
    assert by_id[ep_confirmed]["pred"]["analysis_id"] == "seen"
    assert pinned["config"]["prompt_version"] == "ep-v1"
    assert pinned["aggregate"]["n_skipped"] == 2
