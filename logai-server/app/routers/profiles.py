from fastapi import APIRouter, Depends
from app.core.exceptions import AppException
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.models.schemas import ProfileUpdate, ProfileResponse
from app.services.goals import calculate_goals

router = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])


def _fetch_profile(sb, user_id: str) -> dict:
    result = (
        sb.table("profiles")
        .select("*")
        .eq("id", user_id)
        .is_("deleted_at", "null")
        .maybe_single()
        .execute()
    )
    if result is None or result.data is None:
        raise AppException(404, "Profile not found")
    return result.data


@router.get("/me", response_model=ProfileResponse)
def get_profile(user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    return _fetch_profile(sb, user["id"])


@router.patch("/me", response_model=ProfileResponse)
def update_profile(payload: ProfileUpdate, user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    update_data = payload.model_dump(exclude_none=True)
    if not update_data:
        return _fetch_profile(sb, user["id"])

    # Recalculate goals if body stats changed
    if any(k in update_data for k in ("weight_kg", "height_cm", "age", "sex", "activity_level", "goal")):
        # Fetch current profile to fill in missing fields. `or` (not just
        # .get(..., default)) matters here: existing NULL columns must also
        # fall back to the default, not be passed through as None.
        current = _fetch_profile(sb, user["id"])
        merged = {**current, **update_data}
        goals = calculate_goals(
            merged.get("sex") or "male",
            merged.get("weight_kg") or 70,
            merged.get("height_cm") or 170,
            merged.get("age") or 25,
            merged.get("activity_level") or "moderate",
            merged.get("goal") or "maintain",
        )
        update_data.update(goals)
        update_data["onboarded"] = True

    result = (
        sb.table("profiles")
        .update(update_data)
        .eq("id", user["id"])
        .is_("deleted_at", "null")
        .execute()
    )
    if not result.data:
        raise AppException(404, "Profile not found")
    return result.data[0]
