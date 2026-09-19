from app.services.meal_state import _sanitize_analysis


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
