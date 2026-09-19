"""Meal state tracking — deduplication and portion updates.
Ported from server.py:309-341, redesigned for Supabase."""
import logging
from datetime import datetime, timezone, timedelta
from app.core.supabase import get_supabase_client
from app.models.enums import MealState

logger = logging.getLogger(__name__)

DUPLICATE_WINDOW_MINUTES = 20
PORTION_INCREASE_THRESHOLD = 15

VALID_DETECTION_METHODS = {"packaged_brand", "visual_estimate", "manual"}


def _clamped_int(value, default: int, lo: int, hi: int) -> int:
    try:
        ivalue = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, ivalue))


def _sanitize_analysis(analysis: dict) -> dict:
    """Coerce LLM analysis output into values that satisfy the meal_items
    DB check constraints: portion_eaten_percent and confidence_percent are
    0-100 integers, detection_method is one of a fixed whitelist. Garbage
    or out-of-range values fall back to a safe default instead of hitting
    the DB and raising a check-constraint error."""
    sanitized = dict(analysis)

    sanitized["portion_eaten_percent"] = _clamped_int(
        analysis.get("portion_eaten_percent", 100), default=100, lo=0, hi=100
    )
    sanitized["confidence_percent"] = _clamped_int(
        analysis.get("confidence_percent", 0), default=0, lo=0, hi=100
    )

    detection_method = analysis.get("detection_method")
    if detection_method not in VALID_DETECTION_METHODS:
        detection_method = "visual_estimate"
    sanitized["detection_method"] = detection_method

    return sanitized


def find_or_create_meal(user_id: str, dish_name: str, source: str, analysis: dict) -> tuple[str, str]:
    """Find active meal with same dish in window, or create new.
    Returns (meal_id, action) where action is 'created', 'updated', or 'duplicate'."""
    analysis = _sanitize_analysis(analysis)
    sb = get_supabase_client()
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=DUPLICATE_WINDOW_MINUTES)).isoformat()

    # Check for active meal with same dish in the dedup window
    active = (
        sb.table("meals")
        .select("id, total_calories")
        .eq("user_id", user_id)
        .eq("state", MealState.ACTIVE)
        .is_("deleted_at", "null")
        .gte("started_at", cutoff)
        .execute()
    )

    if active.data:
        meal_id = active.data[0]["id"]
        # Check if this dish already exists in the meal
        existing_items = (
            sb.table("meal_items")
            .select("id, dish_name, portion_eaten_percent")
            .eq("meal_id", meal_id)
            .execute()
        )
        for item in existing_items.data:
            if item["dish_name"].lower() == dish_name.lower():
                old_portion = item["portion_eaten_percent"]
                new_portion = analysis.get("portion_eaten_percent", 100)
                if new_portion - old_portion >= PORTION_INCREASE_THRESHOLD:
                    # Update portion
                    sb.table("meal_items").update({
                        "portion_eaten_percent": new_portion,
                        "calories": analysis.get("calories", 0),
                        "protein_g": analysis.get("protein_g", 0),
                        "carbs_g": analysis.get("carbs_g", 0),
                        "fat_g": analysis.get("fat_g", 0),
                    }).eq("id", item["id"]).execute()
                    _recalculate_meal_totals(meal_id)
                    return meal_id, "updated"
                return meal_id, "duplicate"

        # Different dish in same active meal — add as new item
        _insert_meal_item(meal_id, analysis)
        _recalculate_meal_totals(meal_id)
        return meal_id, "created"

    # No active meal — create new
    new_meal = (
        sb.table("meals")
        .insert({
            "user_id": user_id,
            "state": MealState.ACTIVE,
            "source": source,
            "total_calories": analysis.get("calories", 0),
            "total_protein_g": analysis.get("protein_g", 0),
            "total_carbs_g": analysis.get("carbs_g", 0),
            "total_fat_g": analysis.get("fat_g", 0),
        })
        .execute()
    )
    meal_id = new_meal.data[0]["id"]
    _insert_meal_item(meal_id, analysis)
    return meal_id, "created"


def _insert_meal_item(meal_id: str, analysis: dict):
    sb = get_supabase_client()
    sb.table("meal_items").insert({
        "meal_id": meal_id,
        "dish_name": analysis.get("dish_name", "unknown"),
        "brand": analysis.get("brand"),
        "portion_eaten_percent": analysis.get("portion_eaten_percent", 100),
        "calories": analysis.get("calories", 0),
        "protein_g": analysis.get("protein_g", 0),
        "carbs_g": analysis.get("carbs_g", 0),
        "fat_g": analysis.get("fat_g", 0),
        "fiber_g": analysis.get("fiber_g", 0),
        "sugar_g": analysis.get("sugar_g", 0),
        "sodium_mg": analysis.get("sodium_mg", 0),
        "water_ml": analysis.get("water_ml", 0),
        "portion_size": analysis.get("portion_size"),
        "is_liquid": analysis.get("is_liquid", False),
        "confidence": (analysis.get("confidence_percent", 0) or 0) / 100.0,
        "detection_method": analysis.get("detection_method", "visual_estimate"),
    }).execute()


def _recalculate_meal_totals(meal_id: str):
    sb = get_supabase_client()
    items = sb.table("meal_items").select("calories, protein_g, carbs_g, fat_g").eq("meal_id", meal_id).execute()
    totals = {
        "total_calories": sum(i.get("calories", 0) or 0 for i in items.data),
        "total_protein_g": sum(i.get("protein_g", 0) or 0 for i in items.data),
        "total_carbs_g": sum(i.get("carbs_g", 0) or 0 for i in items.data),
        "total_fat_g": sum(i.get("fat_g", 0) or 0 for i in items.data),
    }
    sb.table("meals").update(totals).eq("id", meal_id).execute()
