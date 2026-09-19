from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Query
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.services.nutrition import calculate_score

router = APIRouter(prefix="/api/v1/nutrition", tags=["nutrition"])


@router.get("/daily")
def get_daily_nutrition(
    days: int = Query(default=7, le=90),
    user: dict = Depends(get_current_user),
):
    sb = get_supabase_client()
    result = (
        sb.table("nutrition_daily")
        .select("*")
        .eq("user_id", user["id"])
        .order("date", desc=True)
        .limit(days)
        .execute()
    )
    return {"days": result.data}


@router.get("/score")
def get_today_score(user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    today = datetime.now(timezone.utc).date().isoformat()

    # Get today's meals
    meals = (
        sb.table("meals")
        .select("total_calories, total_protein_g, total_carbs_g, total_fat_g")
        .eq("user_id", user["id"])
        .is_("deleted_at", "null")
        .gte("started_at", f"{today}T00:00:00Z")
        .execute()
    )

    totals = {
        "total_calories": sum(m.get("total_calories", 0) or 0 for m in meals.data),
        "total_protein_g": sum(m.get("total_protein_g", 0) or 0 for m in meals.data),
        "total_carbs_g": sum(m.get("total_carbs_g", 0) or 0 for m in meals.data),
        "total_fat_g": sum(m.get("total_fat_g", 0) or 0 for m in meals.data),
    }

    profile = sb.table("profiles").select("calorie_goal, protein_goal_g").eq("id", user["id"]).single().execute()
    score = calculate_score(totals, profile.data) if profile.data else 0

    return {"date": today, "score": score, **totals, "meal_count": len(meals.data)}
