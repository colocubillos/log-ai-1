"""Storage path helpers for Supabase Storage buckets."""

MEAL_PHOTOS_BUCKET = "meal-photos"


def photo_storage_path(user_id: str, photo_id: str) -> str:
    return f"{user_id}/{photo_id}.webp"
