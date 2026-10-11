"""scripts.eval_nutrition5k: pure helpers. No network, no model calls."""
import pytest

from scripts.eval_nutrition5k import (
    aggregate,
    item_grams,
    mae,
    mape,
    match_ingredients,
    parse_metadata_row,
    predicted_totals,
    score_dish,
)

ROW = ("dish_1,300.5,193.0,12.0,28.0,18.0,"
       "ingr_1,soy sauce,3.4,1.8,0.0,0.2,0.3,"
       "ingr_2,brown rice,68.0,75.5,0.6,15.6,1.8").split(",")


def _item(name, kcal=100, portion="", **extra):
    return {"dish_name": name, "portion_size_start": portion,
            "nutrition_full_portion": {"calories": kcal, "protein_g": 5, "carbs_g": 10, "fat_g": 2}, **extra}


def test_parse_metadata_row():
    d = parse_metadata_row(ROW + ["", ""])
    assert d["dish_id"] == "dish_1"
    assert (d["calories"], d["grams"], d["fat_g"], d["carbs_g"], d["protein_g"]) == (300.5, 193.0, 12.0, 28.0, 18.0)
    assert d["ingredients"] == [{"name": "soy sauce", "grams": 3.4}, {"name": "brown rice", "grams": 68.0}]


@pytest.mark.parametrize("item,expected", [
    ({"portion_size_start": "about 150 g of rice"}, 150.0),
    ({"portion_size_start": "1 cup (240g)"}, 240.0),
    ({"portion_size_start": "12.5 grams"}, 12.5),
    ({"portion_size_start": "1 cup"}, None),
    ({"portion_size_start": "2 glasses"}, None),
    ({"grams": 80, "portion_size_start": "150 g"}, 80.0),
])
def test_item_grams(item, expected):
    assert item_grams(item) == expected


def test_predicted_totals_full_portion_and_grams_coverage():
    t = predicted_totals([_item("rice", 200, "150 g"), _item("egg", 70, "50g")])
    assert t["calories"] == 270 and t["protein_g"] == 10 and t["grams"] == 200
    assert predicted_totals([_item("rice", portion="150 g"), _item("egg", portion="one")])["grams"] is None


def test_mae_mape():
    assert mae([10, -20]) == 15
    assert mae([]) is None
    assert mape([(100, 110), (200, 100), (0, 50)]) == pytest.approx(30.0)
    assert mape([(0, 5)]) is None


def test_match_ingredients():
    truth = parse_metadata_row(ROW)["ingredients"]
    pairs = match_ingredients([_item("Steamed Brown Rice"), _item("broccoli")], truth)
    assert [(p["dish_name"], t["name"]) for p, t in pairs] == [("Steamed Brown Rice", "brown rice")]


def test_score_and_aggregate():
    truth = parse_metadata_row(ROW)
    row = {**score_dish(truth, [_item("brown rice", 250, "100 g")]), "cost_usd": 0.01}
    assert row["abs_err"]["calories"] == pytest.approx(50.5)
    assert row["ingredient_pairs"][0]["pred_g"] == 100.0
    s = aggregate([row, {"dish_id": "dish_2", "error": "ProviderTimeout", "cost_usd": None}])
    assert (s["n_scored"], s["n_failed"], s["grams_coverage"], s["ingredient_matches"]) == (1, 1, 1, 1)
    assert s["ingredient_grams_mae"] == pytest.approx(32.0)
    assert s["cost_usd"] == 0.01
