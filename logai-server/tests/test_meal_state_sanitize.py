from app.services.meal_state import _clamped_float, _sanitize_analysis


def test_sanitize_clamps_portion_eaten_percent_above_range():
    result = _sanitize_analysis({"portion_eaten_percent": 120})
    assert result["portion_eaten_percent"] == 100


def test_sanitize_defaults_portion_eaten_percent_on_garbage():
    result = _sanitize_analysis({"portion_eaten_percent": "80%"})
    assert result["portion_eaten_percent"] == 100


def test_sanitize_clamps_confidence_percent_above_range():
    result = _sanitize_analysis({"confidence_percent": 110})
    assert result["confidence_percent"] == 100


def test_sanitize_defaults_unknown_detection_method():
    result = _sanitize_analysis({"detection_method": "label"})
    assert result["detection_method"] == "visual_estimate"


def test_sanitize_passes_through_valid_values():
    analysis = {
        "dish_name": "Greek yogurt",
        "portion_eaten_percent": 80,
        "confidence_percent": 90,
        "detection_method": "packaged_brand",
    }
    result = _sanitize_analysis(analysis)
    assert result["portion_eaten_percent"] == 80
    assert result["confidence_percent"] == 90
    assert result["detection_method"] == "packaged_brand"
    assert result["dish_name"] == "Greek yogurt"


def test_sanitize_dish_name_strips_and_defaults():
    assert _sanitize_analysis({"dish_name": "  Greek yogurt  "})["dish_name"] == "Greek yogurt"
    assert _sanitize_analysis({"dish_name": ""})["dish_name"] == "unknown"
    assert _sanitize_analysis({"dish_name": "   "})["dish_name"] == "unknown"
    assert _sanitize_analysis({"dish_name": None})["dish_name"] == "unknown"
    assert _sanitize_analysis({"dish_name": 42})["dish_name"] == "unknown"
    assert _sanitize_analysis({})["dish_name"] == "unknown"


def test_sanitize_nutrition_fields_coerced_to_bounded_ints():
    result = _sanitize_analysis({
        "calories": "150 kcal",   # garbage -> 0
        "protein_g": "12",        # numeric string -> 12
        "carbs_g": 3.9,           # float -> 3
        "fat_g": -5,              # below range -> 0
        "fiber_g": 10**9,         # above range -> 100000
        "sugar_g": None,          # None -> 0
        "sodium_mg": True,        # bool -> 0
        # water_ml missing -> 0
    })
    assert result["calories"] == 0
    assert result["protein_g"] == 12
    assert result["carbs_g"] == 3
    assert result["fat_g"] == 0
    assert result["fiber_g"] == 100000
    assert result["sugar_g"] == 0
    assert result["sodium_mg"] == 0
    assert result["water_ml"] == 0
    for field in ("calories", "protein_g", "carbs_g", "fat_g", "fiber_g", "sugar_g", "sodium_mg", "water_ml"):
        assert isinstance(result[field], int)


def test_sanitize_is_liquid_coerced_to_bool():
    assert _sanitize_analysis({"is_liquid": True})["is_liquid"] is True
    assert _sanitize_analysis({"is_liquid": "true"})["is_liquid"] is True
    assert _sanitize_analysis({"is_liquid": "false"})["is_liquid"] is False
    assert _sanitize_analysis({"is_liquid": "maybe"})["is_liquid"] is False
    assert _sanitize_analysis({"is_liquid": None})["is_liquid"] is False
    assert _sanitize_analysis({"is_liquid": ["x"]})["is_liquid"] is False
    assert _sanitize_analysis({})["is_liquid"] is False


def test_sanitize_brand_null_variants_become_none():
    assert _sanitize_analysis({"brand": None})["brand"] is None
    assert _sanitize_analysis({"brand": ""})["brand"] is None
    assert _sanitize_analysis({"brand": "   "})["brand"] is None
    assert _sanitize_analysis({"brand": "null"})["brand"] is None
    assert _sanitize_analysis({"brand": "NULL"})["brand"] is None
    assert _sanitize_analysis({"brand": " Null "})["brand"] is None
    assert _sanitize_analysis({"brand": "Chobani"})["brand"] == "Chobani"
    assert _sanitize_analysis({"brand": 7})["brand"] == "7"
    assert _sanitize_analysis({})["brand"] is None


def test_find_or_create_meal_uses_sanitized_dish_name():
    from unittest.mock import MagicMock, patch
    from app.services.meal_state import find_or_create_meal

    sb = MagicMock()
    # Active meal exists with one item whose stored name is "Greek yogurt".
    active_chain = sb.table.return_value.select.return_value.eq.return_value.eq.return_value.is_.return_value.gte.return_value.execute
    active_chain.return_value.data = [{"id": "meal-1", "total_calories": 100}]
    items_chain = sb.table.return_value.select.return_value.eq.return_value.execute
    items_chain.return_value.data = [
        {"id": "item-1", "dish_name": "Greek yogurt", "portion_eaten_percent": 100}
    ]

    with patch("app.services.meal_state.get_supabase_client", return_value=sb):
        # Raw name has surrounding whitespace; the sanitized name must match
        # the stored item case-insensitively and be treated as a duplicate.
        meal_id, action = find_or_create_meal(
            "user-1", "  GREEK YOGURT ", "phone",
            {"dish_name": "  GREEK YOGURT ", "portion_eaten_percent": 100},
        )

    assert (meal_id, action) == ("meal-1", "duplicate")
    sb.table.return_value.insert.assert_not_called()


def test_find_or_create_meal_inserts_sanitized_dish_name_for_new_meal():
    from unittest.mock import MagicMock, patch
    from app.services.meal_state import find_or_create_meal

    sb = MagicMock()
    active_chain = sb.table.return_value.select.return_value.eq.return_value.eq.return_value.is_.return_value.gte.return_value.execute
    active_chain.return_value.data = []
    sb.table.return_value.insert.return_value.execute.return_value.data = [{"id": "meal-new"}]

    with patch("app.services.meal_state.get_supabase_client", return_value=sb):
        meal_id, action = find_or_create_meal(
            "user-1", "", "phone",
            {"dish_name": "", "calories": "lots", "brand": "null", "is_liquid": "true"},
        )

    assert (meal_id, action) == ("meal-new", "created")
    inserted = [c.args[0] for c in sb.table.return_value.insert.call_args_list]
    item_rows = [row for row in inserted if "dish_name" in row]
    assert len(item_rows) == 1
    assert item_rows[0]["dish_name"] == "unknown"
    assert item_rows[0]["brand"] is None
    assert item_rows[0]["calories"] == 0
    assert item_rows[0]["is_liquid"] is True


# --- _clamped_float ---------------------------------------------------------------

def test_clamped_float_clamps_and_coerces():
    assert _clamped_float(1.7, default=0.5, lo=0.0, hi=1.0) == 1.0
    assert _clamped_float(-3, default=0.5, lo=0.0, hi=1.0) == 0.0
    assert _clamped_float("0.25", default=0.5, lo=0.0, hi=1.0) == 0.25
    assert _clamped_float(1, default=0.5, lo=0.0, hi=1.0) == 1.0


def test_clamped_float_rejects_bool_nan_and_garbage():
    assert _clamped_float(True, default=0.5, lo=0.0, hi=1.0) == 0.5
    assert _clamped_float(False, default=0.5, lo=0.0, hi=1.0) == 0.5
    assert _clamped_float(float("nan"), default=0.5, lo=0.0, hi=1.0) == 0.5
    assert _clamped_float("high", default=0.5, lo=0.0, hi=1.0) == 0.5
    assert _clamped_float(None, default=0.5, lo=0.0, hi=1.0) == 0.5
