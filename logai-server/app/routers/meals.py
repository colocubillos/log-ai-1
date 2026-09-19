import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.models.schemas import ManualMealRequest
from app.models.enums import MealState
from app.services.nutrition import aggregate_day, refresh_daily

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/meals", tags=["meals"])


@router.get("/today")
def get_today(user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    today = datetime.now(timezone.utc).date()

    totals = aggregate_day(user["id"], today)

    profile = (
        sb.table("profiles")
        .select("calorie_goal, protein_goal_g, carb_goal_g, fat_goal_g")
        .eq("id", user["id"])
        .maybe_single()
        .execute()
    )

    return {
        "date": today.isoformat(),
        "total_calories": totals["total_calories"],
        "total_protein_g": totals["total_protein_g"],
        "total_carbs_g": totals["total_carbs_g"],
        "total_fat_g": totals["total_fat_g"],
        "meals": totals["meals"],
        "goals": profile.data if profile else None,
    }


@router.get("")
def get_meals(user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    result = (
        sb.table("meals")
        .select("*, meal_items(*)")
        .eq("user_id", user["id"])
        .is_("deleted_at", "null")
        .order("started_at", desc=True)
        .limit(100)
        .execute()
    )
    return {"meals": result.data}


@router.post("")
def add_meal_manual(payload: ManualMealRequest, user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    meal = sb.table("meals").insert({
        "user_id": user["id"],
        "state": MealState.CLOSED,
        "source": payload.source,
        "total_calories": payload.calories,
        "total_protein_g": payload.protein_g,
        "total_carbs_g": payload.carbs_g,
        "total_fat_g": payload.fat_g,
    }).execute()

    meal_id = meal.data[0]["id"]
    sb.table("meal_items").insert({
        "meal_id": meal_id,
        "dish_name": payload.dish_name,
        "brand": payload.brand,
        "calories": payload.calories,
        "protein_g": payload.protein_g,
        "carbs_g": payload.carbs_g,
        "fat_g": payload.fat_g,
        "fiber_g": payload.fiber_g,
        "sugar_g": payload.sugar_g,
        "sodium_mg": payload.sodium_mg,
        "water_ml": payload.water_ml,
        "portion_size": payload.portion_size,
        "is_liquid": payload.is_liquid,
        "portion_eaten_percent": 100,
        "confidence": 1.0,
        "detection_method": "manual",
    }).execute()

    try:
        refresh_daily(user["id"], datetime.now(timezone.utc).date())
    except Exception as e:
        logger.warning("nutrition_daily refresh failed after manual add: %s", type(e).__name__)

    return {"status": "created", "meal_id": meal_id}


@router.delete("/{meal_id}")
def delete_meal(meal_id: str, user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    sb.table("meals").update({
        "deleted_at": datetime.now(timezone.utc).isoformat()
    }).eq("id", meal_id).eq("user_id", user["id"]).execute()

    try:
        refresh_daily(user["id"], datetime.now(timezone.utc).date())
    except Exception as e:
        logger.warning("nutrition_daily refresh failed after delete: %s", type(e).__name__)

    return {"status": "deleted"}
