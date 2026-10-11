"""Multi-frame vision-language analysis of a closed eating episode.

One call per provider sees the episode's sampled frames (chronological,
interleaved with their time offsets) and returns a single JSON document:
did the WEARER eat, what was in front of them at the start (the "cart"),
what fraction of each item they consumed, and the nutrition of the FULL
starting portion. The server derives `nutrition_consumed = round(full x
fraction)` so the cart's fraction control can re-derive instantly without a
second model call, and so an eval can score the fraction on its own.

Providers: OpenAI (primary by default) and Gemini (shadow). `analyze_all`
runs every configured provider in a thread pool and captures each
provider's exception instead of raising, so a missing GEMINI_API_KEY or a
Gemini outage never blocks the cart. Every response — success or failure —
is persisted by the caller as an `episode_analyses` row for side-by-side
review.

Prompt text is versioned by PROMPT_VERSION; bump it whenever EPISODE_SYSTEM
or build_user_text changes so stored analyses stay comparable.
"""
from __future__ import annotations

import base64
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import datetime
from typing import Literal

from openai import OpenAI
from pydantic import BaseModel

from app.core.config import settings
from app.models.enums import AnalysisProvider
from app.services.meal_state import (
    NUTRITION_FIELDS,
    NUTRITION_MAX,
    _clamped_float,
    _clamped_int,
    _sanitize_bool,
    _sanitize_brand,
    _sanitize_dish_name,
)

logger = logging.getLogger(__name__)

# ep-v1.1: neutral header ("frames" not "food-positive"), schema example uses actual frame count
# ep-v1.2: portion_grams_start, build-your-own meals as components, brand_hint line
PROMPT_VERSION = "ep-v1.2"
MAX_GRAMS = 5000  # one item's starting portion; 0 = unknown
MAX_ITEMS = 10
MAX_TEXT_LEN = 300
MAX_NOTES_LEN = 1000
IMAGE_MIME = "image/webp"

OPENAI_IMAGE_DETAIL = "high"
OPENAI_MAX_TOKENS = 1500
# Gemini 2.5 models spend "thinking" tokens out of the same output budget as
# the answer, so the cap is generous relative to the ~1500-token JSON we want
# and the thinking budget is pinned low so it cannot eat the whole cap.
GEMINI_MAX_OUTPUT_TOKENS = 8192
GEMINI_THINKING_BUDGET = 1024
TEMPERATURE = 0

# The cart UI only offers these consumed-fraction steps; see snap_fraction.
FRACTION_STEPS = (0.0, 0.25, 0.5, 0.75, 1.0)

# (input USD per 1M tokens, output USD per 1M tokens)
PRICE_PER_M_TOKENS: dict[str, tuple[float, float]] = {
    "gpt-4o": (2.50, 10.00),
    "gemini-2.5-pro": (1.25, 10.00),
}

VALID_DETECTION_METHODS = {"packaged_brand", "visual_estimate"}
DEFAULT_DETECTION_METHOD = "visual_estimate"

Provider = Literal["openai", "gemini"]
Frame = tuple[datetime, bytes]


class ProviderUnavailable(Exception):
    """The provider is not configured (e.g. no API key); nothing was called."""


class ProviderTimeout(Exception):
    """The provider did not answer within analysis_timeout_seconds."""


class ResponseParseError(ValueError):
    """The provider answered, but not with a JSON object we can use.

    `raw_text` keeps whatever the model returned (possibly empty) and `usage`
    its token counts when known, so the caller can persist them on the error
    row instead of discarding the evidence."""

    def __init__(self, message: str = "", raw_text: str = "", usage: dict | None = None):
        super().__init__(message)
        self.raw_text = raw_text if isinstance(raw_text, str) else ""
        self.usage = dict(usage or {})


class ResponseTruncated(ResponseParseError):
    """The provider hit its output-token cap, so the JSON is cut off.
    Distinct from plain garbage: the fix is a bigger budget, not a retry."""


# Grace added to the per-call HTTP timeout before analyze_all gives up on a
# provider's thread (covers client construction + encoding + parsing).
TIMEOUT_GRACE_SECONDS = 5


# --- prompt ---------------------------------------------------------------------

EPISODE_SYSTEM = (
    "You are a nutrition analyst reviewing a short sequence of photos taken by a "
    "camera worn on a person's chest (the \"wearer\"). The camera points forward and "
    "slightly down. Because of this geometry: the wearer's own hands and forearms "
    "enter from the BOTTOM edge of the frame; food or a cup the wearer brings to their "
    "mouth grows larger, moves toward the camera, and then disappears past the bottom "
    "edge; other people's hands and arms enter from the LEFT or RIGHT edges or reach in "
    "from across the table. Your job is to decide whether the WEARER ate or drank, list "
    "what food was in front of them at the start of the sequence, and estimate how much "
    "of each item the wearer consumed by the last frame by comparing early and late "
    "frames. Respond with valid JSON only, exactly matching the requested schema: "
    "integers for nutrition, decimals between 0 and 1 for fractions and confidences, no "
    "ranges, no prose outside the JSON. Report only what is visible; when unsure, lower "
    "the confidence rather than guessing."
)

_QUESTIONS = """Answer four questions.

1. WEARER EATING. Did the wearer themselves eat or drink during this episode?
   Evidence FOR: the wearer's hands entering from the bottom of the frame holding food, utensils or a cup; food or a utensil approaching the camera and then vanishing; a straw, cup rim or fork tip near the bottom-centre of the frame; the portion directly in front of the wearer shrinking across frames.
   Evidence AGAINST: only other people's hands (entering from the sides) touch the food; the food does not change across frames; the food is on a shelf, counter, screen or menu; the wearer is cooking, serving or carrying food without eating it.

2. CART. List every distinct food or drink item that was in front of the wearer in the earliest frame(s), plus any item that appears later and is clearly the wearer's. Merge duplicates. Skip items that clearly belong to someone else. List a build-your-own meal (bowl, burrito, salad, plate) as its separate components (e.g. rice, chicken, beans, salsa), the way restaurants publish their menus; a single packaged product stays one item. At most 10 items.

3. CONSUMPTION. For each item, compare its state in the first frame where it appears with the last frame where it appears and estimate the fraction the WEARER consumed: 0 = untouched, 0.5 = half gone, 1 = finished. If an item leaves the frame while still full and there is no eating evidence, give a low fraction with low confidence. If the item was shared, count only the wearer's share. Give one sentence of evidence per item.

4. NUTRITION. For each item, estimate the weight in grams of the FULL portion visible at the start (for drinks, 1 ml = 1 g), and give nutrition for that full portion (not the consumed part). When a brand or package is identifiable, use that product's real nutrition facts for the visible amount; otherwise estimate from plate, hand and utensil scale.

Return ONLY this JSON:
{
  "wearer_eating": true or false,
  "wearer_confidence": 0.0-1.0,
  "wearer_evidence": "one sentence",
  "items": [
    {
      "dish_name": "brand + product if packaged, otherwise a descriptive name",
      "brand": "brand or null",
      "is_liquid": true or false,
      "detection_method": "packaged_brand" or "visual_estimate",
      "first_seen_frame": 1,
      "last_seen_frame": __LAST_FRAME__,
      "portion_size_start": "short description of the initial visible portion",
      "portion_grams_start": integer grams,
      "consumed_fraction": 0.0-1.0,
      "consumed_confidence": 0.0-1.0,
      "consumed_evidence": "one sentence",
      "nutrition_full_portion": {
        "calories": integer, "protein_g": integer, "carbs_g": integer, "fat_g": integer,
        "fiber_g": integer, "sugar_g": integer, "sodium_mg": integer, "water_ml": integer
      }
    }
  ],
  "episode_notes": "anything the reviewer should know, or empty string"
}"""

FINAL_INSTRUCTION = "Return ONLY the JSON described above."


def questions_for(k: int) -> str:
    """The four questions and schema, with the schema's example
    `last_seen_frame` rendered as the number of frames actually shown."""
    return _QUESTIONS.replace("__LAST_FRAME__", str(max(1, int(k))))


def format_offset(seconds: float) -> str:
    """Seconds since the first frame -> 't+m:ss' (never negative)."""
    total = max(0, int(round(seconds)))
    minutes, secs = divmod(total, 60)
    return f"t+{minutes}:{secs:02d}"


def format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    minutes, secs = divmod(total, 60)
    if minutes == 0:
        return f"{secs} s"
    return f"{minutes} min {secs} s"


def frame_offsets(frame_times: list[datetime]) -> list[float]:
    if not frame_times:
        return []
    start = frame_times[0]
    return [max(0.0, (t - start).total_seconds()) for t in frame_times]


def frame_label(index: int, offset_seconds: float) -> str:
    """'Frame i — t+m:ss' as it appears both in the timeline and before the image."""
    return f"Frame {index} — {format_offset(offset_seconds)}"


def build_user_text(
    frame_times: list[datetime],
    total_frames: int | None = None,
    brand_hint: str | None = None,
) -> str:
    """Header (+ where the wearer is eating) + per-frame timeline + the four
    questions and JSON schema."""
    k = len(frame_times)
    total = k if total_frames is None else max(int(total_frames), k)
    offsets = frame_offsets(frame_times)
    duration = format_duration(offsets[-1] if offsets else 0)

    # Neutral wording: the cheap food gate that let these frames in is not
    # evidence that the wearer ate, and the model must not treat it as such.
    header = (
        f"EPISODE: {total} frames were captured over {duration}. "
        f"You are shown {k} of them in chronological order. Times are offsets from the first frame."
    )
    hint = _sanitize_text(brand_hint, 120)
    if hint:
        header += f"\nThe wearer is eating at {hint}; prefer that menu's item names."
    lines = []
    for i, off in enumerate(offsets, start=1):
        line = frame_label(i, off)
        if i == 1:
            line += " (episode start)"
        if i == k and k > 1:
            line += " (episode end)"
        lines.append(line)

    return header + "\n\n" + "\n".join(lines) + "\n\n" + questions_for(k)


# --- providers ------------------------------------------------------------------

def _get_openai_client() -> OpenAI:
    # SDK default is 600 s; a hung call must not outlive analyze_all's wait.
    return OpenAI(api_key=settings.openai_api_key, timeout=settings.analysis_timeout_seconds)


def _get_gemini_client():
    """Lazy import so the Gemini SDK is only needed when the provider runs."""
    if not settings.gemini_api_key:
        raise ProviderUnavailable("GEMINI_API_KEY is not set")
    from google import genai
    from google.genai import types

    # google-genai's HttpOptions.timeout is in MILLISECONDS (its default is
    # None = no HTTP timeout at all); the SDK divides by 1000 internally.
    return genai.Client(
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(timeout=settings.analysis_timeout_seconds * 1000),
    )


def _usage_from_openai(usage) -> dict:
    if usage is None:
        return {}
    return {
        "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
        "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
    }


def _usage_from_gemini(meta) -> dict:
    if meta is None:
        return {}
    prompt = int(getattr(meta, "prompt_token_count", 0) or 0)
    candidates = int(getattr(meta, "candidates_token_count", 0) or 0)
    thoughts = int(getattr(meta, "thoughts_token_count", 0) or 0)
    total = int(getattr(meta, "total_token_count", 0) or 0)
    # Thinking tokens are billed as output.
    return {
        "prompt_tokens": prompt,
        "completion_tokens": candidates + thoughts,
        "thoughts_tokens": thoughts,
        "total_tokens": total or (prompt + candidates + thoughts),
    }


def _call_openai(frames: list[Frame], user_text: str) -> tuple[str, dict]:
    """Returns (raw_text, usage). Content is interleaved: header text, then
    per frame a 'Frame i — t+m:ss' label followed by the image, then the
    final instruction — 1 + 2k + 1 parts."""
    client = _get_openai_client()
    offsets = frame_offsets([t for t, _ in frames])
    content: list[dict] = [{"type": "text", "text": user_text}]
    for i, ((_, image_bytes), off) in enumerate(zip(frames, offsets), start=1):
        b64 = base64.b64encode(image_bytes).decode("utf-8")
        content.append({"type": "text", "text": frame_label(i, off)})
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:{IMAGE_MIME};base64,{b64}", "detail": OPENAI_IMAGE_DETAIL},
        })
    content.append({"type": "text", "text": FINAL_INSTRUCTION})

    resp = client.chat.completions.create(
        model=settings.openai_episode_model,
        temperature=TEMPERATURE,
        max_tokens=OPENAI_MAX_TOKENS,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": EPISODE_SYSTEM},
            {"role": "user", "content": content},
        ],
    )
    choice = resp.choices[0]
    text = choice.message.content
    usage = _usage_from_openai(getattr(resp, "usage", None))
    if getattr(choice, "finish_reason", None) == "length":
        raise ResponseTruncated("OpenAI hit max_tokens", raw_text=text or "", usage=usage)
    if text is None:
        raise ResponseParseError("empty model response", usage=usage)
    return text, usage


def _call_gemini(frames: list[Frame], user_text: str) -> tuple[str, dict]:
    client = _get_gemini_client()
    from google.genai import types

    offsets = frame_offsets([t for t, _ in frames])
    parts = [types.Part.from_text(text=user_text)]
    for i, ((_, image_bytes), off) in enumerate(zip(frames, offsets), start=1):
        parts.append(types.Part.from_text(text=frame_label(i, off)))
        parts.append(types.Part.from_bytes(data=image_bytes, mime_type=IMAGE_MIME))
    parts.append(types.Part.from_text(text=FINAL_INSTRUCTION))

    resp = client.models.generate_content(
        model=settings.gemini_episode_model,
        contents=[types.Content(role="user", parts=parts)],
        config=types.GenerateContentConfig(
            system_instruction=EPISODE_SYSTEM,
            response_mime_type="application/json",
            temperature=TEMPERATURE,
            max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
            thinking_config=types.ThinkingConfig(thinking_budget=GEMINI_THINKING_BUDGET),
        ),
    )
    text = resp.text
    usage = _usage_from_gemini(getattr(resp, "usage_metadata", None))
    if _gemini_hit_max_tokens(resp, types):
        raise ResponseTruncated("Gemini hit max_output_tokens", raw_text=text or "", usage=usage)
    if text is None:
        raise ResponseParseError("empty model response", usage=usage)
    return text, usage


def _gemini_hit_max_tokens(resp, types) -> bool:
    candidates = getattr(resp, "candidates", None) or []
    if not candidates:
        return False
    reason = getattr(candidates[0], "finish_reason", None)
    if reason is None:
        return False
    if reason == types.FinishReason.MAX_TOKENS:
        return True
    return str(getattr(reason, "name", reason)).upper() == "MAX_TOKENS"


_CALLERS = {
    AnalysisProvider.OPENAI: _call_openai,
    AnalysisProvider.GEMINI: _call_gemini,
}


def model_for(provider: str) -> str:
    if provider == AnalysisProvider.OPENAI:
        return settings.openai_episode_model
    if provider == AnalysisProvider.GEMINI:
        return settings.gemini_episode_model
    raise ValueError(f"unknown analysis provider: {provider!r}")


def estimate_cost(model: str, usage: dict) -> float | None:
    """USD for one call from the price table; None for an unknown model."""
    prices = PRICE_PER_M_TOKENS.get(model)
    if prices is None:
        return None
    in_price, out_price = prices
    prompt = _clamped_int(usage.get("prompt_tokens", 0), default=0, lo=0, hi=10**9)
    completion = _clamped_int(usage.get("completion_tokens", 0), default=0, lo=0, hi=10**9)
    return round((prompt * in_price + completion * out_price) / 1_000_000, 6)


# --- sanitizing -----------------------------------------------------------------

def _sanitize_text(value, max_len: int = MAX_TEXT_LEN) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:max_len]


def _sanitize_nutrition(value) -> dict[str, int]:
    src = value if isinstance(value, dict) else {}
    return {
        field: _clamped_int(src.get(field, 0), default=0, lo=0, hi=NUTRITION_MAX)
        for field in NUTRITION_FIELDS
    }


def snap_fraction(value) -> float:
    """Nearest cart step to a model fraction: one of {0, .25, .5, .75, 1};
    ties go to the lower step (0.125 -> 0.0). The web cart pre-selects this
    step, so a confirmed fraction equal to it is the wearer accepting the
    model, not overriding it."""
    x = _clamped_float(value, default=0.0, lo=0.0, hi=1.0)
    return min(FRACTION_STEPS, key=lambda step: (abs(step - x), step))


def derive_consumed(full: dict, fraction: float) -> dict[str, int]:
    """nutrition_consumed = round(full x fraction), per field."""
    fraction = _clamped_float(fraction, default=0.0, lo=0.0, hi=1.0)
    return {
        field: int(round(_clamped_int(full.get(field, 0), default=0, lo=0, hi=NUTRITION_MAX) * fraction))
        for field in NUTRITION_FIELDS
    }


def _sanitize_item(item: dict, frame_count: int) -> dict:
    k = max(1, int(frame_count))
    first = _clamped_int(item.get("first_seen_frame", 1), default=1, lo=1, hi=k)
    last = _clamped_int(item.get("last_seen_frame", k), default=k, lo=1, hi=k)
    last = max(first, last)

    detection = item.get("detection_method")
    if detection not in VALID_DETECTION_METHODS:
        detection = DEFAULT_DETECTION_METHOD

    fraction = _clamped_float(item.get("consumed_fraction", 0.0), default=0.0, lo=0.0, hi=1.0)
    full = _sanitize_nutrition(item.get("nutrition_full_portion"))

    return {
        "dish_name": _sanitize_dish_name(item.get("dish_name")),
        "brand": _sanitize_brand(item.get("brand")),
        "is_liquid": _sanitize_bool(item.get("is_liquid", False)),
        "detection_method": detection,
        "first_seen_frame": first,
        "last_seen_frame": last,
        "portion_size_start": _sanitize_text(item.get("portion_size_start")),
        "portion_grams_start": _clamped_int(item.get("portion_grams_start", 0), default=0, lo=0, hi=MAX_GRAMS),
        "consumed_fraction": fraction,
        "consumed_confidence": _clamped_float(item.get("consumed_confidence", 0.0), default=0.0, lo=0.0, hi=1.0),
        "consumed_evidence": _sanitize_text(item.get("consumed_evidence")),
        "nutrition_full_portion": full,
        "nutrition_consumed": derive_consumed(full, fraction),
    }


def parse_and_sanitize(text: str, frame_count: int) -> dict:
    """json.loads the model text and coerce every field to the contract.
    Raises ValueError when the text is not a JSON object; every other kind
    of garbage falls back to a safe default rather than raising."""
    raw = text if isinstance(text, str) else ""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError) as e:
        raise ResponseParseError(f"model response is not valid JSON: {type(e).__name__}", raw_text=raw) from e
    if not isinstance(data, dict):
        raise ResponseParseError("model response is not a JSON object", raw_text=raw)

    raw_items = data.get("items")
    items = [
        _sanitize_item(item, frame_count)
        for item in (raw_items if isinstance(raw_items, list) else [])
        if isinstance(item, dict)
    ][:MAX_ITEMS]

    return {
        "wearer_eating": _sanitize_bool(data.get("wearer_eating", False)),
        "wearer_confidence": _clamped_float(data.get("wearer_confidence", 0.0), default=0.0, lo=0.0, hi=1.0),
        "wearer_evidence": _sanitize_text(data.get("wearer_evidence")),
        "items": items,
        "episode_notes": _sanitize_text(data.get("episode_notes"), MAX_NOTES_LEN),
    }


# --- models ---------------------------------------------------------------------

class NutritionBlock(BaseModel):
    calories: int = 0
    protein_g: int = 0
    carbs_g: int = 0
    fat_g: int = 0
    fiber_g: int = 0
    sugar_g: int = 0
    sodium_mg: int = 0
    water_ml: int = 0


class EpisodeItem(BaseModel):
    dish_name: str
    brand: str | None = None
    is_liquid: bool = False
    detection_method: str = DEFAULT_DETECTION_METHOD
    first_seen_frame: int = 1
    last_seen_frame: int = 1
    portion_size_start: str = ""
    portion_grams_start: float = 0
    consumed_fraction: float = 0.0
    consumed_confidence: float = 0.0
    consumed_evidence: str = ""
    nutrition_full_portion: NutritionBlock
    nutrition_consumed: NutritionBlock
    # set by nutrition_lookup.ground_items (finalize), never by the model
    nutrition_source: str | None = None
    food_ref_id: str | None = None
    food_ref_name: str | None = None


PARSED_FIELDS = ("wearer_eating", "wearer_confidence", "wearer_evidence", "items", "episode_notes")


class EpisodeAnalysis(BaseModel):
    wearer_eating: bool
    wearer_confidence: float
    wearer_evidence: str = ""
    items: list[EpisodeItem]
    episode_notes: str = ""

    provider: str
    model: str
    prompt_version: str = PROMPT_VERSION
    raw_text: str
    usage: dict = {}
    latency_ms: int
    cost_usd: float | None = None

    def parsed(self) -> dict:
        """The sanitized contract document, as stored in episode_analyses.parsed."""
        return self.model_dump(include=set(PARSED_FIELDS))

    def raw_response(self) -> dict:
        return {"text": self.raw_text, "usage": dict(self.usage)}


# --- entry points ---------------------------------------------------------------

def analyze_episode(
    frames: list[Frame],
    provider: Provider,
    total_frames: int | None = None,
    brand_hint: str | None = None,
) -> EpisodeAnalysis:
    """Run one provider over the sampled frames. Raises ProviderUnavailable
    when the provider is not configured, ValueError on an unusable
    response, and whatever the SDK raises on transport errors."""
    if not frames:
        raise ValueError("no frames to analyze")
    caller = _CALLERS.get(provider)
    if caller is None:
        raise ValueError(f"unknown analysis provider: {provider!r}")
    model = model_for(provider)

    user_text = build_user_text([t for t, _ in frames], total_frames, brand_hint)
    started = time.monotonic()
    raw_text, usage = caller(frames, user_text)
    latency_ms = int((time.monotonic() - started) * 1000)

    try:
        parsed = parse_and_sanitize(raw_text, len(frames))
    except ResponseParseError as e:
        e.usage = dict(usage or {})  # the error row keeps the token counts too
        raise
    return EpisodeAnalysis(
        **parsed,
        provider=str(provider),
        model=model,
        prompt_version=PROMPT_VERSION,
        raw_text=raw_text,
        usage=usage,
        latency_ms=latency_ms,
        cost_usd=estimate_cost(model, usage),
    )


def analyze_all(
    frames: list[Frame],
    providers: list[str],
    total_frames: int | None = None,
    brand_hint: str | None = None,
) -> dict[str, EpisodeAnalysis | Exception]:
    """Run every provider concurrently. Never raises: each provider's
    exception is returned in its slot so the caller can persist an error
    row and still use whichever providers succeeded.

    Each provider gets analysis_timeout_seconds (+ grace) from the moment
    the pool starts; a provider still running after that is recorded as
    ProviderTimeout and its thread is abandoned rather than waited for, so
    one hung shadow call can never hold up persisting the primary result."""
    providers = list(dict.fromkeys(providers))
    if not providers:
        return {}
    results: dict[str, EpisodeAnalysis | Exception] = {}
    deadline = time.monotonic() + settings.analysis_timeout_seconds + TIMEOUT_GRACE_SECONDS
    pool = ThreadPoolExecutor(max_workers=len(providers))
    try:
        futures = {
            provider: pool.submit(analyze_episode, frames, provider, total_frames, brand_hint)
            for provider in providers
        }
        for provider, future in futures.items():
            try:
                results[provider] = future.result(timeout=max(0.0, deadline - time.monotonic()))
            except FutureTimeoutError:
                logger.warning("Episode analysis via %s timed out after %ss", provider, settings.analysis_timeout_seconds)
                results[provider] = ProviderTimeout(f"{provider} exceeded {settings.analysis_timeout_seconds}s")
            except Exception as e:  # noqa: BLE001 — captured per provider by design
                logger.warning("Episode analysis via %s failed: %s", provider, type(e).__name__)
                results[provider] = e
    finally:
        # Do not block on a hung provider thread; it dies with the process.
        pool.shutdown(wait=False, cancel_futures=True)
    return results
