import logging
import uuid
from datetime import date, datetime, timezone
from fastapi import APIRouter, Depends, Query
from app.core.exceptions import AppException
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.models.schemas import ManualMealRequest, MealItemsReplaceRequest
from app.models.enums import MealState
from app.routers.episodes import _signed_urls
from app.services.meal_state import _sanitize_analysis, refresh_daily_quietly, replace_meal_items
from app.services.nutrition_lookup import ground_typed
from app.services.nutrition import aggregate_day, get_zone, local_day_bounds, refresh_daily

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/meals", tags=["meals"])

WATER_GOAL_ML = 2000  # the same for everyone, as the Flask app had it


@router.get("/today")
def get_today(
    tz: str = Query(default="UTC", max_length=64),
    user: dict = Depends(get_current_user),
):
    """Totals for today in the user's own time zone `tz` (IANA name), UTC if omitted."""
    sb = get_supabase_client()
    today = datetime.now(get_zone(tz)).date()

    totals = aggregate_day(user["id"], today, tz)

    profile = (
        sb.table("profiles")
        .select("calorie_goal, protein_goal_g, carb_goal_g, fat_goal_g")
        .eq("id", user["id"])
        .maybe_single()
        .execute()
    )
    goals = profile.data if profile else None

    return {
        "date": today.isoformat(),
        "total_calories": totals["total_calories"],
        "total_protein_g": totals["total_protein_g"],
        "total_carbs_g": totals["total_carbs_g"],
        "total_fat_g": totals["total_fat_g"],
        "total_water_ml": totals["total_water_ml"],
        "total_liquids": totals["total_liquids"],
        "meals": totals["meals"],
        "goals": {**goals, "water_goal_ml": WATER_GOAL_ML} if goals else None,
    }


@router.get("")
def get_meals(
    day: date | None = Query(default=None, alias="date"),
    tz: str = Query(default="UTC", max_length=64),
    user: dict = Depends(get_current_user),
):
    """Newest meals first (100 max), or one local day's with ?date=&tz=.
    Each meal carries `episode`: the {id, state} of the eating episode that
    logged it (drives the "Auto-logged · Review" badge), or null, and
    `thumbnail_url`: a signed URL of one of its photos, or null."""
    sb = get_supabase_client()
    query = (
        sb.table("meals")
        .select("*, meal_items(*, food_reference(name)), eating_episodes(id, state), photos(storage_path)")
        .eq("user_id", user["id"])
        .is_("deleted_at", "null")
    )
    if day is not None:
        start, end = local_day_bounds(day, tz)
        query = query.gte("started_at", start).lt("started_at", end)
    result = query.order("started_at", desc=True).limit(100).execute()
    meals = list(result.data or [])
    thumb_path = {}
    for meal in meals:
        episodes = meal.pop("eating_episodes", None) or []
        meal["episode"] = episodes[0] if episodes else None
        photos = meal.pop("photos", None) or []
        if photos:
            thumb_path[meal["id"]] = photos[0].get("storage_path")
    urls = _signed_urls(sb, list(thumb_path.values()))
    for meal in meals:
        meal["thumbnail_url"] = urls.get(thumb_path.get(meal["id"]))
    return {"meals": meals}


@router.post("")
def add_meal_manual(payload: ManualMealRequest, user: dict = Depends(get_current_user)):
    """A typed meal. With grams (or no calories) the item is looked up in
    food_reference and the reference numbers replace the typed ones."""
    sb = get_supabase_client()
    [item] = ground_typed([payload.model_dump()])
    meal = sb.table("meals").insert({
        "user_id": user["id"],
        "state": MealState.CLOSED,
        "source": payload.source,
        "total_calories": item["calories"],
        "total_protein_g": item["protein_g"],
        "total_carbs_g": item["carbs_g"],
        "total_fat_g": item["fat_g"],
    }).execute()

    meal_id = meal.data[0]["id"]
    sb.table("meal_items").insert({
        "meal_id": meal_id,
        "dish_name": payload.dish_name,
        "brand": payload.brand,
        **{f: item[f] for f in ("calories", "protein_g", "carbs_g", "fat_g", "fiber_g", "sugar_g", "sodium_mg", "water_ml")},
        "portion_size": payload.portion_size,
        "is_liquid": payload.is_liquid,
        "portion_eaten_percent": 100,
        "confidence": 1.0,
        "detection_method": "manual",
        "nutrition_source": item["nutrition_source"],
        "food_ref_id": item["food_ref_id"],
        "grams": item.get("grams"),
    }).execute()

    try:
        refresh_daily(user["id"], datetime.now(timezone.utc).date())
    except Exception as e:
        logger.warning("nutrition_daily refresh failed after manual add: %s", type(e).__name__)

    return {"status": "created", "meal_id": meal_id}


@router.put("/{meal_id}/items")
def replace_items(meal_id: uuid.UUID, payload: MealItemsReplaceRequest, user: dict = Depends(get_current_user)):
    """Replace a manual meal's items. An episode's meal is edited through the
    episode's confirm instead, so the wearer's review stays the ground truth.
    Items with grams (or no calories) are looked up in food_reference."""
    sb = get_supabase_client()
    mid = str(meal_id)
    meal = (
        sb.table("meals")
        .select("id, started_at")
        .eq("id", mid)
        .eq("user_id", user["id"])
        .is_("deleted_at", "null")
        .limit(1)
        .execute()
    )
    if not meal.data:
        raise AppException(404, "Meal not found")
    linked = sb.table("eating_episodes").select("id").eq("meal_id", mid).limit(1).execute()
    if linked.data:
        raise AppException(409, "Edit this meal from its episode")

    replace_meal_items(mid, [
        _sanitize_analysis({**item, "detection_method": "manual", "confidence_percent": 100})
        for item in ground_typed([item.model_dump() for item in payload.items])
    ])
    refresh_daily_quietly(user["id"], meal.data[0]["started_at"])
    return {"status": "updated", "meal_id": mid, "items": len(payload.items)}


@router.delete("/{meal_id}")
def delete_meal(meal_id: str, user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    res = sb.table("meals").update({
        "deleted_at": datetime.now(timezone.utc).isoformat()
    }).eq("id", meal_id).eq("user_id", user["id"]).execute()

    # Refresh the meal's own day, not today: History can delete past meals.
    rows = res.data if res is not None else None
    started_at = rows[0].get("started_at") if rows else None
    refresh_daily_quietly(user["id"], started_at or datetime.now(timezone.utc).isoformat())

    return {"status": "deleted"}
