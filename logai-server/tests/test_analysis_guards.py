"""analysis.py must tolerate an empty (None) model response, no network;
the necklace food gate must ask the strict "eating / about to eat" question
and never hang on a slow call."""
from unittest.mock import MagicMock, patch

from app.core.config import settings
from app.services import analysis
from app.services.analysis import FOOD_GATE_PROMPT, analyze_food, check_food_present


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


def test_check_food_present_asks_the_strict_eating_question():
    client = _client_returning("NO")
    with patch("app.services.analysis._get_client", return_value=client):
        assert check_food_present(b"img") is False
    kwargs = client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == "gpt-4o-mini"
    text_part = kwargs["messages"][0]["content"][0]
    assert text_part == {"type": "text", "text": FOOD_GATE_PROMPT}
    assert FOOD_GATE_PROMPT == (
        "Is there food or a drink that the person is eating, drinking, or about to eat right in front of them "
        "(on a plate, in a wrapper, in their hand, or being lifted to their mouth)? Ignore an unattended cup, mug, "
        "bottle, or packaged item just sitting on a desk or shelf. Reply only: YES or NO"
    )


def test_gate_client_gets_analysis_timeout():
    with patch.object(analysis, "OpenAI") as ctor, patch.object(settings, "analysis_timeout_seconds", 42):
        analysis._get_client()
    assert ctor.call_args.kwargs["timeout"] == 42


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
