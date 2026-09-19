from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.models.schemas import ManualMealRequest
from app.models.enums import MealState

router = APIRouter(prefix="/api/v1/meals", tags=["meals"])


@router.get("/today")
def get_today(user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    today = datetime.now(timezone.utc).date().isoformat()

    meals = (
        sb.table("meals")
        .select("*, meal_items(*)")
        .eq("user_id", user["id"])
        .is_("deleted_at", "null")
        .gte("started_at", f"{today}T00:00:00Z")
        .lt("started_at", f"{today}T23:59:59Z")
        .order("started_at", desc=True)
        .execute()
    )

    profile = sb.table("profiles").select("calorie_goal, protein_goal_g, carb_goal_g, fat_goal_g").eq("id", user["id"]).single().execute()

    total_cal = sum(m.get("total_calories", 0) or 0 for m in meals.data)
    total_pro = sum(m.get("total_protein_g", 0) or 0 for m in meals.data)
    total_carb = sum(m.get("total_carbs_g", 0) or 0 for m in meals.data)
    total_fat = sum(m.get("total_fat_g", 0) or 0 for m in meals.data)

    return {
        "date": today,
        "total_calories": total_cal,
        "total_protein_g": total_pro,
        "total_carbs_g": total_carb,
        "total_fat_g": total_fat,
        "meals": meals.data,
        "goals": profile.data if profile.data else None,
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

    return {"status": "created", "meal_id": meal_id}


@router.delete("/{meal_id}")
def delete_meal(meal_id: str, user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    sb.table("meals").update({
        "deleted_at": datetime.now(timezone.utc).isoformat()
    }).eq("id", meal_id).eq("user_id", user["id"]).execute()
    return {"status": "deleted"}
