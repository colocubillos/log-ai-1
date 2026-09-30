"""scripts.seed_food_reference: pure helpers. No network."""
from scripts.seed_food_reference import map_nutrients, portion_desc


def test_map_nutrients_accepts_sr_ids_and_fndds_numbers():
    sr = map_nutrients({"1008": "89", "1003": "1.09", "1093": "1", "1051": "74.91", "1162": "8.7"})
    assert sr["calories"] == 89 and sr["protein_g"] == 1.09 and sr["sodium_mg"] == 1 and sr["water_ml"] == 74.91
    assert sr["fat_g"] is None  # missing stays unknown, not 0
    fndds = map_nutrients({"208": "52", "205": "4.83", "269": "4.88", "291": "", "301": "125"})
    assert fndds == {"calories": 52, "protein_g": None, "carbs_g": 4.83, "fat_g": None,
                     "fiber_g": None, "sugar_g": 4.88, "sodium_mg": None, "water_ml": None}


def test_portion_desc_fndds_and_sr():
    assert portion_desc({"portion_description": "1 cup"}, {}) == "1 cup"
    sr = {"portion_description": "", "amount": "1", "measure_unit_id": "1000", "modifier": "sliced"}
    assert portion_desc(sr, {"1000": "cup"}) == "1 cup sliced"
    assert portion_desc({**sr, "measure_unit_id": "9999"}, {"9999": "undetermined"}) == "1 sliced"
