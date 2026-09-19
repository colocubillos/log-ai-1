from fastapi import APIRouter, Depends
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.models.schemas import ProfileUpdate, ProfileResponse
from app.services.goals import calculate_goals

router = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])


@router.get("/me", response_model=ProfileResponse)
def get_profile(user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    result = sb.table("profiles").select("*").eq("id", user["id"]).is_("deleted_at", "null").single().execute()
    return result.data


@router.patch("/me", response_model=ProfileResponse)
def update_profile(payload: ProfileUpdate, user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    update_data = payload.model_dump(exclude_none=True)
    if not update_data:
        result = sb.table("profiles").select("*").eq("id", user["id"]).single().execute()
        return result.data

    # Recalculate goals if body stats changed
    if any(k in update_data for k in ("weight_kg", "height_cm", "age", "sex", "activity_level", "goal")):
        # Fetch current profile to fill in missing fields
        current = sb.table("profiles").select("*").eq("id", user["id"]).single().execute()
        merged = {**current.data, **update_data}
        goals = calculate_goals(
            merged.get("sex", "male"),
            merged.get("weight_kg", 70),
            merged.get("height_cm", 170),
            merged.get("age", 25),
            merged.get("activity_level", "moderate"),
            merged.get("goal", "maintain"),
        )
        update_data.update(goals)
        update_data["onboarded"] = True

    result = sb.table("profiles").update(update_data).eq("id", user["id"]).execute()
    return result.data[0]
