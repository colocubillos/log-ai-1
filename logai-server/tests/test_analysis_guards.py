"""analysis.py must tolerate an empty (None) model response, no network."""
from unittest.mock import MagicMock, patch

from app.services.analysis import analyze_food, check_food_present


def _client_returning(content):
    client = MagicMock()
    choice = MagicMock()
    choice.message.content = content
    client.chat.completions.create.return_value.choices = [choice]
    return client


def test_check_food_present_none_content_is_no():
    with patch("app.services.analysis._get_client", return_value=_client_returning(None)):
        assert check_food_present(b"img") is False


def test_check_food_present_yes():
    with patch("app.services.analysis._get_client", return_value=_client_returning(" yes ")):
        assert check_food_present(b"img") is True


def test_analyze_food_none_content_returns_none():
    with patch("app.services.analysis._get_client", return_value=_client_returning(None)):
        assert analyze_food(b"img", skip_food_check=True) is None


def test_analyze_food_non_object_json_returns_none():
    with patch("app.services.analysis._get_client", return_value=_client_returning("[1, 2]")):
        assert analyze_food(b"img", skip_food_check=True) is None


def test_analyze_food_garbage_confidence_returns_none():
    body = '{"food_detected": true, "confidence_percent": "high"}'
    with patch("app.services.analysis._get_client", return_value=_client_returning(body)):
        assert analyze_food(b"img", skip_food_check=True) is None


def test_analyze_food_happy_path():
    body = '{"food_detected": true, "confidence_percent": 90, "dish_name": "Apple"}'
    with patch("app.services.analysis._get_client", return_value=_client_returning(body)):
        result = analyze_food(b"img", skip_food_check=True)
    assert result["dish_name"] == "Apple"
