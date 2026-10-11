"""Nutrition score calculation and daily aggregation."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from app.core.exceptions import AppException
from app.core.supabase import get_supabase_client


def calculate_score(totals: dict, goals: dict) -> int:
    """Deterministic 0-100 nutrition score from macros vs goals."""
    if not goals or not goals.get("calorie_goal"):
        return 0

    score = 100.0
    cal_goal = goals["calorie_goal"]
    cal_actual = totals.get("total_calories", 0)

    # Calorie adherence (40 points)
    if cal_goal > 0:
        cal_ratio = cal_actual / cal_goal
        if cal_ratio > 1.2 or cal_ratio < 0.5:
            score -= 40
        elif cal_ratio > 1.1 or cal_ratio < 0.7:
            score -= 20
        elif cal_ratio > 1.05 or cal_ratio < 0.85:
            score -= 10

    # Protein (30 points)
    protein_goal = goals.get("protein_goal_g", 0)
    protein_actual = totals.get("total_protein_g", 0)
    if protein_goal > 0:
        protein_ratio = protein_actual / protein_goal
        if protein_ratio < 0.6:
            score -= 30
        elif protein_ratio < 0.8:
            score -= 15

    # Balance penalty (30 points) — fiber and sugar
    fiber = totals.get("total_fiber_g", 0)
    sugar = totals.get("total_sugar_g", 0)
    if fiber < 15:
        score -= 10
    if sugar > 50:
        score -= 10
    sodium = totals.get("total_sodium_mg", 0)
    if sodium > 2300:
        score -= 10

    return max(0, min(100, int(score)))


def get_zone(tz: str) -> ZoneInfo:
    """The IANA time zone named `tz` (e.g. Asia/Kolkata); 422 if unknown."""
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise AppException(422, "Unknown time zone") from e


def local_day_bounds(day: date, tz: str) -> tuple[str, str]:
    """[start, end) of `day` in time zone `tz`, as UTC ISO strings."""
    zone = get_zone(tz)
    start = datetime.combine(day, time.min, zone)
    end = datetime.combine(day + timedelta(days=1), time.min, zone)
    return start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()


def aggregate_day(user_id: str, day: date, tz: str = "UTC") -> dict:
    """Aggregate a user's non-deleted meals for one calendar day [day, day+1)
    in time zone `tz` (UTC unless given). Sums every meal_item's macro/micro
    fields; falls back to the meal's own total_calories/protein_g/carbs_g/fat_g
    only when a meal has no items (fiber/sugar/sodium have no meal-level
    fallback). Drinking water sums only is_liquid items: solids carry water_ml
    too (their moisture), which nobody drank."""
    sb = get_supabase_client()
    start, end = local_day_bounds(day, tz)

    result = (
        sb.table("meals")
        .select("*, meal_items(*)")
        .eq("user_id", user_id)
        .is_("deleted_at", "null")
        .gte("started_at", start)
        .lt("started_at", end)
        .execute()
    )
    meals = result.data or []

    totals = {
        "total_calories": 0,
        "total_protein_g": 0,
        "total_carbs_g": 0,
        "total_fat_g": 0,
        "total_fiber_g": 0,
        "total_sugar_g": 0,
        "total_sodium_mg": 0,
        "total_water_ml": 0,
        "total_liquids": [],
    }

    for meal in meals:
        items = meal.get("meal_items") or []
        if items:
            for item in items:
                totals["total_calories"] += item.get("calories", 0) or 0
                totals["total_protein_g"] += item.get("protein_g", 0) or 0
                totals["total_carbs_g"] += item.get("carbs_g", 0) or 0
                totals["total_fat_g"] += item.get("fat_g", 0) or 0
                totals["total_fiber_g"] += item.get("fiber_g", 0) or 0
                totals["total_sugar_g"] += item.get("sugar_g", 0) or 0
                totals["total_sodium_mg"] += item.get("sodium_mg", 0) or 0
                if item.get("is_liquid"):
                    water_ml = item.get("water_ml", 0) or 0
                    totals["total_water_ml"] += water_ml
                    totals["total_liquids"].append({
                        "name": item.get("dish_name"),
                        "water_ml": water_ml,
                        "calories": item.get("calories", 0) or 0,
                    })
        else:
            # No items recorded for this meal — fall back to the meal's own
            # macro totals. There is no meal-level fiber/sugar/sodium to
            # fall back to, so those stay at whatever items contributed.
            totals["total_calories"] += meal.get("total_calories", 0) or 0
            totals["total_protein_g"] += meal.get("total_protein_g", 0) or 0
            totals["total_carbs_g"] += meal.get("total_carbs_g", 0) or 0
            totals["total_fat_g"] += meal.get("total_fat_g", 0) or 0

    totals["meal_count"] = len(meals)
    totals["meals"] = meals
    return totals


def refresh_daily(user_id: str, day: date) -> None:
    """Recompute today's aggregate + score and upsert the nutrition_daily row."""
    sb = get_supabase_client()
    totals = aggregate_day(user_id, day)

    profile = (
        sb.table("profiles")
        .select("calorie_goal, protein_goal_g")
        .eq("id", user_id)
        .maybe_single()
        .execute()
    )
    goals = profile.data if profile else None
    score = calculate_score(totals, goals)
    upsert_daily(user_id, day, totals, score)


def upsert_daily(user_id: str, target_date: date, totals: dict, score: int):
    """Insert or update daily nutrition aggregate."""
    sb = get_supabase_client()
    sb.table("nutrition_daily").upsert({
        "user_id": user_id,
        "date": target_date.isoformat(),
        "total_calories": totals.get("total_calories", 0),
        "total_protein_g": totals.get("total_protein_g", 0),
        "total_carbs_g": totals.get("total_carbs_g", 0),
        "total_fat_g": totals.get("total_fat_g", 0),
        "total_fiber_g": totals.get("total_fiber_g", 0),
        "total_sugar_g": totals.get("total_sugar_g", 0),
        "total_sodium_mg": totals.get("total_sodium_mg", 0),
        "score": score,
        "meal_count": totals.get("meal_count", 0),
    }, on_conflict="user_id,date").execute()
