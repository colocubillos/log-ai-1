"""Unit tests for the multi-frame VLM analysis (services/episode_analysis.py).
No network: provider clients are patched at _get_openai_client /
_get_gemini_client and the assertions are on the requests the service
builds and on how it sanitizes what comes back."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import settings
from app.services import episode_analysis as ea
from app.services.episode_analysis import (
    EPISODE_SYSTEM,
    FINAL_INSTRUCTION,
    MAX_ITEMS,
    PROMPT_VERSION,
    EpisodeAnalysis,
    ProviderTimeout,
    ProviderUnavailable,
    ResponseParseError,
    ResponseTruncated,
    analyze_all,
    analyze_episode,
    build_user_text,
    derive_consumed,
    estimate_cost,
    format_offset,
    parse_and_sanitize,
)

T0 = datetime(2026, 9, 19, 12, 0, 0, tzinfo=timezone.utc)


def _times(*seconds: int) -> list[datetime]:
    return [T0 + timedelta(seconds=s) for s in seconds]


def _frames(*seconds: int) -> list[tuple[datetime, bytes]]:
    return [(t, f"img{i}".encode()) for i, t in enumerate(_times(*seconds))]


def _item(**overrides) -> dict:
    item = {
        "dish_name": "Chicken burrito",
        "brand": None,
        "is_liquid": False,
        "detection_method": "visual_estimate",
        "first_seen_frame": 1,
        "last_seen_frame": 3,
        "portion_size_start": "one whole burrito",
        "consumed_fraction": 0.5,
        "consumed_confidence": 0.8,
        "consumed_evidence": "half remains in the last frame",
        "nutrition_full_portion": {
            "calories": 400, "protein_g": 25, "carbs_g": 45, "fat_g": 13,
            "fiber_g": 5, "sugar_g": 3, "sodium_mg": 900, "water_ml": 0,
        },
    }
    item.update(overrides)
    return item


def _doc(**overrides) -> dict:
    doc = {
        "wearer_eating": True,
        "wearer_confidence": 0.9,
        "wearer_evidence": "hand from the bottom edge lifts the burrito",
        "items": [_item()],
        "episode_notes": "",
    }
    doc.update(overrides)
    return doc


# --- prompt text ------------------------------------------------------------------

def test_format_offset():
    assert format_offset(0) == "t+0:00"
    assert format_offset(5) == "t+0:05"
    assert format_offset(100) == "t+1:40"
    assert format_offset(620) == "t+10:20"
    assert format_offset(-3) == "t+0:00"
    assert format_offset(59.6) == "t+1:00"


def test_build_user_text_lists_frames_with_offsets_and_markers():
    text = build_user_text(_times(0, 100, 200, 300, 400, 500, 620), total_frames=62)

    assert text.startswith(
        "EPISODE: 62 frames were captured over 10 min 20 s. "
        "You are shown 7 of them in chronological order. Times are offsets from the first frame."
    )
    assert "food-positive" not in text  # the gate's verdict is not evidence of eating
    lines = text.splitlines()
    assert "Frame 1 — t+0:00 (episode start)" in lines
    assert "Frame 2 — t+1:40" in lines
    assert "Frame 7 — t+10:20 (episode end)" in lines
    assert sum(1 for line in lines if line.startswith("Frame ")) == 7
    assert "(episode end)" not in lines[lines.index("Frame 2 — t+1:40")]
    # The four questions and the schema follow the timeline.
    for marker in ("1. WEARER EATING", "2. CART", "3. CONSUMPTION", "4. NUTRITION", '"nutrition_full_portion"'):
        assert marker in text
    assert text.index("Frame 7") < text.index("Answer four questions.")
    # The schema example's last_seen_frame is the number of frames shown, not a hardcoded 7.
    assert '"first_seen_frame": 1,' in text
    assert '"last_seen_frame": 7,' in text


def test_build_user_text_schema_example_tracks_shown_frame_count():
    three = build_user_text(_times(0, 30, 60), total_frames=62)
    assert '"last_seen_frame": 3,' in three and '"last_seen_frame": 7,' not in three
    assert '"first_seen_frame": 1,' in three
    one = build_user_text(_times(0))
    assert '"last_seen_frame": 1,' in one
    assert "__LAST_FRAME__" not in three and "__LAST_FRAME__" not in one


def test_build_user_text_defaults_total_to_shown_and_never_below_it():
    text = build_user_text(_times(0, 30))
    assert text.startswith("EPISODE: 2 frames were captured over 30 s. You are shown 2 of them")
    # A stale/undercounted total can't claim fewer frames than are shown.
    assert build_user_text(_times(0, 30, 60), total_frames=1).startswith("EPISODE: 3 frames")


# --- parse_and_sanitize ---------------------------------------------------------

def test_parse_happy_path_derives_consumed_nutrition():
    parsed = parse_and_sanitize(json.dumps(_doc()), frame_count=3)

    assert parsed["wearer_eating"] is True
    assert parsed["wearer_confidence"] == 0.9
    assert parsed["wearer_evidence"] == "hand from the bottom edge lifts the burrito"
    assert parsed["episode_notes"] == ""
    assert len(parsed["items"]) == 1
    item = parsed["items"][0]
    assert item["dish_name"] == "Chicken burrito"
    assert item["brand"] is None
    assert item["consumed_fraction"] == 0.5
    assert item["nutrition_full_portion"]["calories"] == 400
    assert item["nutrition_consumed"] == {
        "calories": 200, "protein_g": 12, "carbs_g": 22, "fat_g": 6,
        "fiber_g": 2, "sugar_g": 2, "sodium_mg": 450, "water_ml": 0,
    }


def test_parse_clamps_fractions_confidences_and_frames():
    doc = _doc(
        wearer_confidence=7,
        items=[_item(consumed_fraction=1.7, consumed_confidence=-0.2, first_seen_frame=0, last_seen_frame=99)],
    )
    parsed = parse_and_sanitize(json.dumps(doc), frame_count=5)

    assert parsed["wearer_confidence"] == 1.0
    item = parsed["items"][0]
    assert item["consumed_fraction"] == 1.0
    assert item["consumed_confidence"] == 0.0
    assert item["first_seen_frame"] == 1
    assert item["last_seen_frame"] == 5
    # Full fraction: consumed equals the full portion.
    assert item["nutrition_consumed"] == item["nutrition_full_portion"]


def test_parse_enforces_last_seen_frame_at_least_first():
    doc = _doc(items=[_item(first_seen_frame=4, last_seen_frame=2)])
    item = parse_and_sanitize(json.dumps(doc), frame_count=5)["items"][0]
    assert (item["first_seen_frame"], item["last_seen_frame"]) == (4, 4)


def test_parse_caps_items_and_drops_non_dicts():
    items = [_item(dish_name=f"dish {i}") for i in range(MAX_ITEMS + 4)]
    items.insert(2, "not an item")
    items.insert(5, None)
    items.insert(7, [1, 2])
    parsed = parse_and_sanitize(json.dumps(_doc(items=items)), frame_count=3)

    names = [i["dish_name"] for i in parsed["items"]]
    assert len(names) == MAX_ITEMS
    assert names == [f"dish {i}" for i in range(MAX_ITEMS)]


def test_parse_errors_carry_the_raw_text():
    with pytest.raises(ResponseParseError) as info:
        parse_and_sanitize("[1, 2]", frame_count=3)
    assert info.value.raw_text == "[1, 2]"
    with pytest.raises(ResponseParseError) as info:
        parse_and_sanitize("{oops", frame_count=3)
    assert info.value.raw_text == "{oops"


def test_parse_non_object_raises_value_error():
    with pytest.raises(ValueError):
        parse_and_sanitize("[1, 2, 3]", frame_count=3)
    with pytest.raises(ValueError):
        parse_and_sanitize('"just a string"', frame_count=3)
    with pytest.raises(ValueError):
        parse_and_sanitize("not json at all", frame_count=3)


def test_parse_garbage_types_fall_back_to_defaults():
    doc = {
        "wearer_eating": "yes",
        "wearer_confidence": "very",
        "wearer_evidence": ["not", "a", "string"],
        "items": [{
            "dish_name": "   ",
            "brand": "null",
            "is_liquid": "true",
            "detection_method": "guess",
            "first_seen_frame": "two",
            "last_seen_frame": None,
            "portion_size_start": 12,
            "consumed_fraction": "half",
            "consumed_confidence": True,
            "consumed_evidence": None,
            "nutrition_full_portion": {"calories": "lots", "protein_g": -5, "carbs_g": 10**9, "fat_g": True},
        }],
        "episode_notes": 42,
    }
    parsed = parse_and_sanitize(json.dumps(doc), frame_count=4)

    assert parsed["wearer_eating"] is True
    assert parsed["wearer_confidence"] == 0.0
    assert parsed["wearer_evidence"] == ""
    assert parsed["episode_notes"] == ""
    item = parsed["items"][0]
    assert item["dish_name"] == "unknown"
    assert item["brand"] is None
    assert item["is_liquid"] is True
    assert item["detection_method"] == "visual_estimate"
    assert item["first_seen_frame"] == 1
    assert item["last_seen_frame"] == 4
    assert item["portion_size_start"] == ""
    assert item["consumed_fraction"] == 0.0
    assert item["consumed_confidence"] == 0.0
    assert item["consumed_evidence"] == ""
    assert item["nutrition_full_portion"] == {
        "calories": 0, "protein_g": 0, "carbs_g": ea.NUTRITION_MAX, "fat_g": 0,
        "fiber_g": 0, "sugar_g": 0, "sodium_mg": 0, "water_ml": 0,
    }
    assert all(v == 0 for v in item["nutrition_consumed"].values())


def test_parse_items_missing_or_not_a_list_gives_empty_cart():
    assert parse_and_sanitize(json.dumps(_doc(items="none")), frame_count=3)["items"] == []
    assert parse_and_sanitize("{}", frame_count=3)["items"] == []


def test_parse_truncates_long_text_fields():
    doc = _doc(wearer_evidence="x" * 1000, episode_notes="n" * 5000)
    parsed = parse_and_sanitize(json.dumps(doc), frame_count=3)
    assert len(parsed["wearer_evidence"]) == ea.MAX_TEXT_LEN
    assert len(parsed["episode_notes"]) == ea.MAX_NOTES_LEN


def test_derive_consumed_rounds_per_field():
    full = {"calories": 333, "protein_g": 10, "carbs_g": 1, "fat_g": 0,
            "fiber_g": 7, "sugar_g": 2, "sodium_mg": 1001, "water_ml": 250}
    assert derive_consumed(full, 0.5) == {
        "calories": 166, "protein_g": 5, "carbs_g": 0, "fat_g": 0,
        "fiber_g": 4, "sugar_g": 1, "sodium_mg": 500, "water_ml": 125,
    }
    assert derive_consumed(full, 0.0) == {k: 0 for k in full}
    assert derive_consumed(full, 1.0) == full
    assert derive_consumed(full, "bad") == {k: 0 for k in full}


# --- snap_fraction --------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (0.0, 0.0), (0.1, 0.0), (0.124, 0.0),
    (0.125, 0.0),    # tie -> lower step
    (0.126, 0.25), (0.3, 0.25), (0.375, 0.25), (0.376, 0.5),
    (0.5, 0.5), (0.62, 0.5), (0.625, 0.5), (0.7, 0.75), (0.875, 0.75), (0.876, 1.0),
    (0.9, 1.0), (1.0, 1.0),
    (1.7, 1.0), (-0.4, 0.0),   # clamped first
    ("garbage", 0.0), (None, 0.0),
])
def test_snap_fraction_nearest_step_ties_to_lower(value, expected):
    assert ea.snap_fraction(value) == expected
    assert ea.snap_fraction(value) in ea.FRACTION_STEPS


# --- cost -----------------------------------------------------------------------

def test_estimate_cost_known_and_unknown_model():
    usage = {"prompt_tokens": 1_000_000, "completion_tokens": 100_000}
    assert estimate_cost("gpt-4o", usage) == pytest.approx(2.50 + 1.00)
    assert estimate_cost("gemini-2.5-pro", usage) == pytest.approx(1.25 + 1.00)
    assert estimate_cost("gpt-4o", {"prompt_tokens": 12_345, "completion_tokens": 678}) == pytest.approx(
        (12_345 * 2.50 + 678 * 10.00) / 1_000_000, abs=1e-6
    )
    assert estimate_cost("gpt-99-turbo", usage) is None
    assert estimate_cost("gpt-4o", {}) == 0.0
    assert estimate_cost("gpt-4o", {"prompt_tokens": "lots"}) == 0.0


# --- OpenAI ---------------------------------------------------------------------

def _openai_client(content: str | None, prompt_tokens=1200, completion_tokens=300, finish_reason="stop"):
    client = MagicMock()
    choice = MagicMock()
    choice.message.content = content
    choice.finish_reason = finish_reason
    resp = client.chat.completions.create.return_value
    resp.choices = [choice]
    resp.usage = SimpleNamespace(
        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )
    return client


def test_openai_call_builds_interleaved_high_detail_json_request():
    frames = _frames(0, 100, 620)
    client = _openai_client(json.dumps(_doc()))

    with patch.object(ea, "_get_openai_client", return_value=client):
        result = analyze_episode(frames, "openai", total_frames=62)

    kwargs = client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == settings.openai_episode_model
    assert kwargs["response_format"] == {"type": "json_object"}
    assert kwargs["temperature"] == 0
    assert kwargs["max_tokens"] == ea.OPENAI_MAX_TOKENS
    system, user = kwargs["messages"]
    assert system == {"role": "system", "content": EPISODE_SYSTEM}
    assert user["role"] == "user"

    content = user["content"]
    k = len(frames)
    assert len(content) == 1 + 2 * k + 1
    assert content[0]["type"] == "text"
    assert content[0]["text"].startswith("EPISODE: 62 frames were captured over 10 min 20 s.")
    assert content[-1] == {"type": "text", "text": FINAL_INSTRUCTION}

    labels = [content[1 + 2 * i]["text"] for i in range(k)]
    images = [content[2 + 2 * i] for i in range(k)]
    assert labels == ["Frame 1 — t+0:00", "Frame 2 — t+1:40", "Frame 3 — t+10:20"]
    for i, part in enumerate(images):
        assert part["type"] == "image_url"
        assert part["image_url"]["detail"] == "high"
        assert part["image_url"]["url"].startswith("data:image/webp;base64,")
        assert part["image_url"]["url"].endswith(ea.base64.b64encode(frames[i][1]).decode())

    assert isinstance(result, EpisodeAnalysis)
    assert result.provider == "openai"
    assert result.model == settings.openai_episode_model
    assert result.prompt_version == PROMPT_VERSION
    assert result.wearer_eating is True
    assert result.items[0].nutrition_consumed.calories == 200
    assert result.usage == {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500}
    assert result.cost_usd == pytest.approx((1200 * 2.50 + 300 * 10.00) / 1_000_000)
    assert result.latency_ms >= 0
    assert result.raw_text == json.dumps(_doc())
    assert result.raw_response() == {"text": json.dumps(_doc()), "usage": result.usage}
    assert set(result.parsed()) == {"wearer_eating", "wearer_confidence", "wearer_evidence", "items", "episode_notes"}
    assert result.parsed()["items"][0]["nutrition_consumed"]["calories"] == 200


def test_openai_empty_content_raises_parse_error():
    with patch.object(ea, "_get_openai_client", return_value=_openai_client(None)):
        with pytest.raises(ResponseParseError):
            analyze_episode(_frames(0, 10), "openai")


def test_openai_length_finish_reason_raises_truncated_even_with_parsable_text():
    # A cut-off document can still happen to be valid JSON; the finish reason wins.
    client = _openai_client(json.dumps(_doc()), finish_reason="length")
    with patch.object(ea, "_get_openai_client", return_value=client):
        with pytest.raises(ResponseTruncated) as info:
            analyze_episode(_frames(0, 10), "openai")
    # The evidence travels with the exception so the error row can keep it.
    assert info.value.raw_text == json.dumps(_doc())
    assert info.value.usage == {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500}


def test_openai_garbage_text_raises_parse_error_not_truncated():
    with patch.object(ea, "_get_openai_client", return_value=_openai_client("{not json")):
        with pytest.raises(ResponseParseError) as info:
            analyze_episode(_frames(0, 10), "openai")
    assert not isinstance(info.value, ResponseTruncated)
    assert isinstance(info.value, ValueError)
    assert info.value.raw_text == "{not json"
    assert info.value.usage == {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500}


def test_openai_empty_content_error_has_empty_raw_text_but_usage():
    with patch.object(ea, "_get_openai_client", return_value=_openai_client(None)):
        with pytest.raises(ResponseParseError) as info:
            analyze_episode(_frames(0, 10), "openai")
    assert info.value.raw_text == ""
    assert info.value.usage["prompt_tokens"] == 1200


def test_response_parse_error_defaults_and_non_string_raw_text():
    plain = ResponseParseError("x")
    assert plain.raw_text == "" and plain.usage == {}
    assert ResponseParseError("x", raw_text=None).raw_text == ""  # type: ignore[arg-type]
    assert str(ResponseParseError("boom")) == "boom"


def test_openai_client_gets_analysis_timeout():
    with patch.object(ea, "OpenAI") as ctor, patch.object(settings, "analysis_timeout_seconds", 42):
        ea._get_openai_client()
    assert ctor.call_args.kwargs["timeout"] == 42


def test_analyze_episode_rejects_empty_frames_and_unknown_provider():
    with pytest.raises(ValueError):
        analyze_episode([], "openai")
    with pytest.raises(ValueError):
        analyze_episode(_frames(0, 10), "anthropic")  # type: ignore[arg-type]


# --- Gemini ---------------------------------------------------------------------

def test_gemini_unavailable_without_key_raises_provider_unavailable():
    with patch.object(settings, "gemini_api_key", None):
        with pytest.raises(ProviderUnavailable):
            analyze_episode(_frames(0, 10), "gemini")
    with patch.object(settings, "gemini_api_key", ""):
        with pytest.raises(ProviderUnavailable):
            ea._get_gemini_client()


def _gemini_client(text: str | None, prompt=2000, candidates=400, thoughts=900, finish_reason="STOP"):
    from google.genai import types

    client = MagicMock()
    resp = client.models.generate_content.return_value
    resp.text = text
    resp.candidates = [SimpleNamespace(finish_reason=types.FinishReason(finish_reason))]
    resp.usage_metadata = SimpleNamespace(
        prompt_token_count=prompt,
        candidates_token_count=candidates,
        thoughts_token_count=thoughts,
        total_token_count=prompt + candidates + thoughts,
    )
    return client


def test_gemini_call_passes_system_instruction_json_mime_and_interleaved_parts():
    from google.genai import types

    frames = _frames(0, 100, 620)
    client = _gemini_client(json.dumps(_doc()))

    with patch.object(ea, "_get_gemini_client", return_value=client):
        result = analyze_episode(frames, "gemini", total_frames=62)

    kwargs = client.models.generate_content.call_args.kwargs
    assert kwargs["model"] == settings.gemini_episode_model
    config = kwargs["config"]
    assert config.system_instruction == EPISODE_SYSTEM
    assert config.response_mime_type == "application/json"
    assert config.temperature == 0
    assert config.max_output_tokens == ea.GEMINI_MAX_OUTPUT_TOKENS == 8192
    # Thinking shares the output budget; pin it so it cannot eat the whole cap.
    assert isinstance(config.thinking_config, types.ThinkingConfig)
    assert config.thinking_config.thinking_budget == ea.GEMINI_THINKING_BUDGET == 1024

    (content,) = kwargs["contents"]
    assert isinstance(content, types.Content)
    assert content.role == "user"
    parts = content.parts
    k = len(frames)
    assert len(parts) == 1 + 2 * k + 1
    assert parts[0].text.startswith("EPISODE: 62 frames")
    assert parts[-1].text == FINAL_INSTRUCTION
    for i in range(k):
        assert parts[1 + 2 * i].text == ["Frame 1 — t+0:00", "Frame 2 — t+1:40", "Frame 3 — t+10:20"][i]
        blob = parts[2 + 2 * i].inline_data
        assert blob.mime_type == "image/webp"
        assert blob.data == frames[i][1]

    assert result.provider == "gemini"
    assert result.model == settings.gemini_episode_model
    # Thinking tokens are billed as output.
    assert result.usage == {
        "prompt_tokens": 2000, "completion_tokens": 1300, "thoughts_tokens": 900, "total_tokens": 3300,
    }
    assert result.cost_usd == pytest.approx((2000 * 1.25 + 1300 * 10.00) / 1_000_000)


def test_gemini_empty_text_raises_parse_error():
    with patch.object(ea, "_get_gemini_client", return_value=_gemini_client(None)):
        with pytest.raises(ResponseParseError):
            analyze_episode(_frames(0, 10), "gemini")


def test_gemini_max_tokens_finish_reason_raises_truncated_with_partial_text():
    client = _gemini_client('{"wearer_eating": true, "items": [{"dish_na', finish_reason="MAX_TOKENS")
    with patch.object(ea, "_get_gemini_client", return_value=client):
        with pytest.raises(ResponseTruncated) as info:
            analyze_episode(_frames(0, 10), "gemini")
    assert info.value.raw_text == '{"wearer_eating": true, "items": [{"dish_na'
    assert info.value.usage["thoughts_tokens"] == 900


def test_gemini_max_tokens_detected_by_name_when_enum_differs():
    client = _gemini_client("{}")
    client.models.generate_content.return_value.candidates = [SimpleNamespace(finish_reason="MAX_TOKENS")]
    with patch.object(ea, "_get_gemini_client", return_value=client):
        with pytest.raises(ResponseTruncated):
            analyze_episode(_frames(0, 10), "gemini")


def test_gemini_no_candidates_is_not_truncated():
    client = _gemini_client(json.dumps(_doc()))
    client.models.generate_content.return_value.candidates = None
    with patch.object(ea, "_get_gemini_client", return_value=client):
        assert analyze_episode(_frames(0, 10), "gemini").wearer_eating is True


def test_gemini_client_gets_timeout_in_milliseconds():
    import google.genai as genai

    with patch.object(genai, "Client") as ctor, \
            patch.object(settings, "gemini_api_key", "k"), \
            patch.object(settings, "analysis_timeout_seconds", 42):
        ea._get_gemini_client()
    http_options = ctor.call_args.kwargs["http_options"]
    assert http_options.timeout == 42_000  # HttpOptions.timeout is in ms
    assert ctor.call_args.kwargs["api_key"] == "k"


# --- analyze_all ------------------------------------------------------------------

def test_analyze_all_captures_exceptions_per_provider():
    frames = _frames(0, 100)
    openai_client = _openai_client(json.dumps(_doc()))

    with patch.object(ea, "_get_openai_client", return_value=openai_client), \
            patch.object(settings, "gemini_api_key", None):
        results = analyze_all(frames, ["openai", "gemini"])

    assert set(results) == {"openai", "gemini"}
    assert isinstance(results["openai"], EpisodeAnalysis)
    assert isinstance(results["gemini"], ProviderUnavailable)


def test_analyze_all_captures_transport_and_parse_errors():
    frames = _frames(0, 100)
    openai_client = MagicMock()
    openai_client.chat.completions.create.side_effect = RuntimeError("boom")
    gemini_client = _gemini_client("[]")  # valid JSON, not an object

    with patch.object(ea, "_get_openai_client", return_value=openai_client), \
            patch.object(ea, "_get_gemini_client", return_value=gemini_client):
        results = analyze_all(frames, ["openai", "gemini"])

    assert isinstance(results["openai"], RuntimeError)
    assert isinstance(results["gemini"], ValueError)


def test_analyze_all_records_truncation_and_parse_errors_by_type():
    frames = _frames(0, 100)
    with patch.object(ea, "_get_openai_client", return_value=_openai_client("x", finish_reason="length")), \
            patch.object(ea, "_get_gemini_client", return_value=_gemini_client("not json")):
        results = analyze_all(frames, ["openai", "gemini"])
    assert type(results["openai"]) is ResponseTruncated
    assert type(results["gemini"]) is ResponseParseError


def test_analyze_all_times_out_hung_provider_without_blocking_the_other():
    started = threading.Event()

    def fake_analyze(frames, provider, total_frames=None, brand_hint=None):
        if provider == "gemini":
            started.set()
            time.sleep(1.0)  # far longer than the patched budget
            return "late"
        return "openai-ok"

    with patch.object(ea, "analyze_episode", side_effect=fake_analyze), \
            patch.object(settings, "analysis_timeout_seconds", 0), \
            patch.object(ea, "TIMEOUT_GRACE_SECONDS", 0.2):
        t0 = time.monotonic()
        results = analyze_all(_frames(0, 1), ["openai", "gemini"])
        elapsed = time.monotonic() - t0

    assert started.is_set()
    assert results["openai"] == "openai-ok"
    assert isinstance(results["gemini"], ProviderTimeout)
    assert elapsed < 0.8  # returned at the deadline, not after the 1 s sleep


def test_analyze_all_empty_providers_and_dedup():
    assert analyze_all(_frames(0, 1), []) == {}
    with patch.object(ea, "analyze_episode", return_value="ok") as run:
        results = analyze_all(_frames(0, 1), ["openai", "openai"], total_frames=9)
    assert results == {"openai": "ok"}
    run.assert_called_once()
    assert run.call_args.args[1:] == ("openai", 9, None)


def test_ep_v1_2_asks_for_grams_components_and_takes_brand_hint():
    text = build_user_text(_times(0, 30), brand_hint="Chipotle")
    assert "portion_grams_start" in text and "separate components" in text
    assert "The wearer is eating at Chipotle" in text
    assert "eating at" not in build_user_text(_times(0, 30))
    assert PROMPT_VERSION == "ep-v1.2"


def test_sanitize_item_clamps_portion_grams():
    assert ea._sanitize_item({"portion_grams_start": 250}, 3)["portion_grams_start"] == 250
    assert ea._sanitize_item({"portion_grams_start": -5}, 3)["portion_grams_start"] == 0
    assert ea._sanitize_item({"portion_grams_start": "junk"}, 3)["portion_grams_start"] == 0
    assert ea._sanitize_item({"portion_grams_start": 10**9}, 3)["portion_grams_start"] == 5000
