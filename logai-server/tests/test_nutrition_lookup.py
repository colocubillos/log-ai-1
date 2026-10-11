"""ground_items with a fake embedder/matcher — no network."""
from app.services.nutrition_lookup import SOURCE_MANUAL, SOURCE_VLM, ground_items

BANANA = {"id": "r-banana", "source": "usda_fndds", "name": "Banana, raw", "brand": None, "similarity": 0.68,
          "calories": 89, "protein_g": 1.1, "carbs_g": 22.8, "fat_g": 0.3, "fiber_g": 2.6, "sugar_g": 12.2,
          "sodium_mg": 1, "water_ml": 74.9, "portions": [{"desc": "1 medium", "grams": 118}]}
BOWL_GENERIC = {"id": "r-rice", "source": "usda_sr", "name": "Rice, white, cooked", "brand": None,
                "similarity": 0.80, "calories": 130, "protein_g": 2.7, "carbs_g": 28, "fat_g": 0.3, "portions": []}
BOWL_BRAND = {"id": "r-chip", "source": "brand_crawl", "name": "White Rice", "brand": "Chipotle",
              "similarity": 0.62, "calories": 160, "protein_g": 3, "carbs_g": 34, "fat_g": 2, "portions": []}
VLM_NUTRITION = {"calories": 150, "protein_g": 2, "carbs_g": 30, "fat_g": 1,
                 "fiber_g": 0, "sugar_g": 0, "sodium_mg": 0, "water_ml": 0}


def _item(name, grams=0, brand=None, fraction=1.0, nutrition=VLM_NUTRITION):
    return {"dish_name": name, "brand": brand, "portion_grams_start": grams,
            "consumed_fraction": fraction, "nutrition_full_portion": dict(nutrition)}


def _fake_matcher(generic, by_brand=None):
    calls = []

    def matcher(vector, brand=None, k=5):
        calls.append(brand)
        return list((by_brand or {}).get(brand, [])) if brand else list(generic)
    matcher.calls = calls
    return matcher


def _embed(texts):
    return [[0.0] * 3 for _ in texts]


def test_scales_per_100g_by_grams_and_derives_consumed():
    [out] = ground_items([_item("banana", grams=200, fraction=0.5)], embed=_embed,
                         matcher=_fake_matcher([BANANA]), threshold=0.5)
    assert out["nutrition_source"] == "usda_fndds" and out["food_ref_id"] == "r-banana"
    assert out["nutrition_full_portion"]["calories"] == 178  # 89 x 2
    assert out["nutrition_full_portion"]["carbs_g"] == 46  # 22.8 x 2 = 45.6
    assert out["nutrition_consumed"]["calories"] == 89


def test_below_threshold_keeps_vlm_numbers():
    [out] = ground_items([_item("banana", grams=200)], embed=_embed,
                         matcher=_fake_matcher([BANANA]), threshold=0.7)
    assert out["nutrition_source"] == SOURCE_VLM and out["food_ref_id"] is None
    assert out["nutrition_full_portion"] == VLM_NUTRITION


def test_no_grams_keeps_vlm_numbers_even_on_a_match():
    [out] = ground_items([_item("banana", grams=0)], embed=_embed, matcher=_fake_matcher([BANANA]), threshold=0.5)
    assert out["nutrition_source"] == SOURCE_VLM


def test_typed_name_only_uses_the_rows_first_portion():
    empty = {k: 0 for k in VLM_NUTRITION}
    [out] = ground_items([_item("banana", nutrition=empty)], fallback_source=SOURCE_MANUAL,
                         embed=_embed, matcher=_fake_matcher([BANANA]), threshold=0.5)
    assert out["portion_grams_start"] == 118 and out["nutrition_full_portion"]["calories"] == 105


def test_brand_row_beats_a_more_similar_generic_row():
    matcher = _fake_matcher([BOWL_GENERIC], {"Chipotle": [BOWL_BRAND]})
    [out] = ground_items([_item("white rice", grams=100, brand="Chipotle")], embed=_embed, matcher=matcher, threshold=0.5)
    assert out["nutrition_source"] == "brand_crawl" and out["nutrition_full_portion"]["calories"] == 160


def test_brand_hint_applies_when_item_brand_is_null():
    matcher = _fake_matcher([BOWL_GENERIC], {"Chipotle": [BOWL_BRAND]})
    [out] = ground_items([_item("white rice", grams=100)], brand_hint="Chipotle", embed=_embed,
                         matcher=matcher, threshold=0.5)
    assert matcher.calls[0] == "Chipotle" and out["food_ref_id"] == "r-chip"


def test_no_brand_rows_falls_through_to_generic():
    matcher = _fake_matcher([BOWL_GENERIC], {})
    [out] = ground_items([_item("white rice", grams=100)], brand_hint="Nowhere", embed=_embed,
                         matcher=matcher, threshold=0.5)
    assert matcher.calls == ["Nowhere", None] and out["food_ref_id"] == "r-rice"


def test_lookup_outage_falls_back_without_raising():
    def broken(texts):
        raise RuntimeError("down")
    [out] = ground_items([_item("banana", grams=100)], fallback_source=SOURCE_MANUAL, embed=broken,
                         matcher=_fake_matcher([BANANA]))
    assert out["nutrition_source"] == SOURCE_MANUAL and out["nutrition_full_portion"] == VLM_NUTRITION


def test_density_gate_skips_an_implausible_row_for_the_next():
    dried = dict(BANANA, id="r-dried", name="Banana, dried", similarity=0.9, calories=346)
    [out] = ground_items([_item("banana", grams=100, nutrition=dict(VLM_NUTRITION, calories=90))], embed=_embed,
                         matcher=_fake_matcher([dried, BANANA]), threshold=0.5, density_ratio=3.0)
    assert out["food_ref_id"] == "r-banana"


def test_typed_names_need_every_word_and_prefer_unprocessed_rows():
    baked = dict(BANANA, id="r-baked", name="Banana, baked", similarity=0.59)
    raw = dict(BANANA, similarity=0.58)
    plantain = dict(BANANA, id="r-plantain", name="Plantain, raw", similarity=0.7)
    empty = {k: 0 for k in VLM_NUTRITION}
    [out] = ground_items([_item("banana", nutrition=empty)], fallback_source=SOURCE_MANUAL, typed=True,
                         embed=_embed, matcher=_fake_matcher([plantain, baked, raw]))
    assert out["food_ref_id"] == "r-banana"


def test_ground_typed_keeps_typed_calories_and_grounds_grams_or_blank_items(monkeypatch):
    from app.services import nutrition_lookup
    monkeypatch.setattr(nutrition_lookup, "match_food", lambda v, brand=None, k=5: [] if brand else [BANANA])
    typed, weighed, blank = nutrition_lookup.ground_typed([
        {"dish_name": "banana", "calories": 250},
        {"dish_name": "banana", "calories": 250, "grams": 50},
        {"dish_name": "banana", "calories": 0},
    ])
    assert typed["calories"] == 250 and typed["nutrition_source"] == SOURCE_MANUAL and typed["food_ref_id"] is None
    assert weighed["calories"] == 44 and weighed["grams"] == 50 and weighed["nutrition_source"] == "usda_fndds"
    assert blank["calories"] == 105 and blank["grams"] == 118  # one medium banana
