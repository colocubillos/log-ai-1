"""OpenAI Vision food analysis — ported from server.py:491-544."""
import base64
import json
import logging
from openai import OpenAI
from app.core.config import settings

logger = logging.getLogger(__name__)

CONFIDENCE_MIN = 55

FOOD_SYSTEM = (
    "You are an expert nutrition AI that recognizes packaged food brands worldwide — "
    "including local/regional brands in any country, not only US ones. You always respond "
    "with valid JSON only: concrete integer values, no ranges, no vague words. "
    "Report only what you can actually see."
)

FOOD_PROMPT = (
    "This photo is from a chest-worn camera looking at the food in front of the person. "
    "Identify what they are eating or drinking and give accurate nutrition for the portion "
    "that is actually visible.\n\n"
    "HOW TO ANALYZE:\n"
    "1) PACKAGING FIRST: look for any wrapper, bottle, can, box, cup, or label — even partly "
    "visible. Read the brand and product name. If the text is unclear, use the colors, logo, and "
    "package shape to identify the product. When you recognize a specific product, use that "
    "product's real nutrition facts for the amount shown.\n"
    "2) NO PACKAGING: identify the dish and estimate the portion by comparing it to the plate, "
    "hand, or utensils in the frame.\n"
    "3) PORTION: judge how much is really there and how much is left (full, half, almost done). "
    "Count calories only for the visible portion, not a whole package or a default serving.\n"
    "4) The camera angle is from the chest (above/side), not a clean product shot.\n\n"
    "Return ONLY this JSON:\n"
    "{\n"
    '  "food_detected": true or false,\n'
    '  "dish_name": "brand + product if packaged, otherwise descriptive name",\n'
    '  "brand": "brand name or null",\n'
    '  "calories": integer,\n'
    '  "protein_g": integer,\n'
    '  "carbs_g": integer,\n'
    '  "fat_g": integer,\n'
    '  "fiber_g": integer,\n'
    '  "sugar_g": integer,\n'
    '  "sodium_mg": integer,\n'
    '  "water_ml": integer,\n'
    '  "portion_size": "short description",\n'
    '  "portion_eaten_percent": 0-100,\n'
    '  "is_liquid": boolean,\n'
    '  "confidence_percent": integer,\n'
    '  "detection_method": "packaged_brand" or "visual_estimate"\n'
    "}"
)


# The necklace food gate: a frame counts as food only when the wearer is
# plausibly eating or about to. An unattended mug or bottle on a desk used to
# pass the old "any food or drink visible?" wording and keep episodes open
# (and frames retained) all day.
FOOD_GATE_PROMPT = (
    "Is there food or a drink that the person is eating, drinking, or about to eat right in "
    "front of them (on a plate, in a wrapper, in their hand, or being lifted to their mouth)? "
    "Ignore an unattended cup, mug, bottle, or packaged item just sitting on a desk or shelf. "
    "Reply only: YES or NO"
)


def _get_client() -> OpenAI:
    # SDK default is 600 s; a hung gate call would stall the upload worker.
    return OpenAI(api_key=settings.openai_api_key, timeout=settings.analysis_timeout_seconds)


def check_food_present(image_bytes: bytes) -> bool:
    """Quick gpt-4o-mini check: is the person eating / about to eat what is
    in front of them? (FOOD_GATE_PROMPT — deliberately stricter than "is
    there food".)"""
    client = _get_client()
    image_data = base64.b64encode(image_bytes).decode("utf-8")
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": FOOD_GATE_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/webp;base64,{image_data}", "detail": "low"}}
            ]
        }],
        max_tokens=5,
    )
    content = resp.choices[0].message.content
    if content is None:
        logger.info("Food check: empty model response, treating as NO")
        return False
    answer = content.strip().upper()
    logger.info("Food check: %s", answer)
    return "YES" in answer


def analyze_food(image_bytes: bytes, skip_food_check: bool = False) -> dict | None:
    """Two-step analysis: cheap food check, then detailed analysis.
    Returns parsed result dict, or None if no food detected."""
    if not skip_food_check and not check_food_present(image_bytes):
        return None

    client = _get_client()
    image_data = base64.b64encode(image_bytes).decode("utf-8")
    resp = client.chat.completions.create(
        model="gpt-4o",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": FOOD_SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": FOOD_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/webp;base64,{image_data}", "detail": "high"}}
            ]}
        ],
        max_tokens=600,
    )
    content = resp.choices[0].message.content
    if content is None:
        logger.info("Analysis: empty model response")
        return None
    content = content.strip()
    logger.info("Analysis result: %s...", content[:100])

    try:
        result = json.loads(content)
    except json.JSONDecodeError:
        logger.error("Failed to parse analysis response")
        return None

    if not isinstance(result, dict):
        logger.error("Analysis response was not a JSON object")
        return None

    if not result.get("food_detected"):
        return None
    confidence = result.get("confidence_percent", 0)
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or confidence < CONFIDENCE_MIN:
        logger.info("Low or unusable confidence: %r", confidence)
        return None

    return result
