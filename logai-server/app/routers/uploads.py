import logging
import uuid
from fastapi import APIRouter, Depends, File, UploadFile, BackgroundTasks
from app.core.security import resolve_upload_auth
from app.core.supabase import get_supabase_client
from app.services.image import strip_exif_and_compress, upload_to_storage
from app.services.analysis import analyze_food
from app.services.meal_state import find_or_create_meal
from app.models.enums import PhotoStatus

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])


def _process_photo(photo_id: str, user_id: str, compressed: bytes, source: str):
    """Background task: analyze photo and create/update meal."""
    sb = get_supabase_client()
    try:
        sb.table("photos").update({"status": PhotoStatus.ANALYZING}).eq("id", photo_id).execute()
        result = analyze_food(compressed)
        if not result:
            sb.table("photos").update({"status": PhotoStatus.COMPLETE}).eq("id", photo_id).execute()
            return

        meal_id, action = find_or_create_meal(user_id, result.get("dish_name", "unknown"), source, result)
        sb.table("photos").update({
            "status": PhotoStatus.COMPLETE,
            "meal_id": meal_id,
        }).eq("id", photo_id).execute()
        logger.info(f"Photo {photo_id}: {action} meal {meal_id} — {result.get('dish_name')}")
    except Exception as e:
        logger.error(f"Photo {photo_id} processing failed: {e}")
        sb.table("photos").update({"status": PhotoStatus.FAILED}).eq("id", photo_id).execute()


@router.post("")
async def upload_photo(
    background_tasks: BackgroundTasks,
    photo: UploadFile = File(...),
    user: dict = Depends(resolve_upload_auth),
):
    image_bytes = await photo.read()
    original_size = len(image_bytes)

    compressed, width, height = strip_exif_and_compress(image_bytes)
    compressed_size = len(compressed)

    sb = get_supabase_client()
    photo_id = str(uuid.uuid4())
    storage_path = upload_to_storage(user["id"], photo_id, compressed)

    sb.table("photos").insert({
        "id": photo_id,
        "user_id": user["id"],
        "storage_path": storage_path,
        "status": PhotoStatus.PENDING,
        "original_size_bytes": original_size,
        "compressed_size_bytes": compressed_size,
        "exif_stripped": True,
        "width": width,
        "height": height,
    }).execute()

    # jwt callers upload from phone/web; device_key callers are necklace hardware.
    # meals.source has a DB check constraint of necklace|phone|manual|web, so a
    # raw "jwt" or "device_key" value must never be passed through as-is.
    source = "necklace" if user.get("source") == "device_key" else "phone"

    background_tasks.add_task(_process_photo, photo_id, user["id"], compressed, source)

    return {"status": "accepted", "photo_id": photo_id}
