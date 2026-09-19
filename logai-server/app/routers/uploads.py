import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, UploadFile, BackgroundTasks
from PIL import UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from app.core.exceptions import AppException
from app.core.security import resolve_upload_auth
from app.core.supabase import get_supabase_client
from app.services.image import strip_exif_and_compress, upload_to_storage
from app.services.analysis import analyze_food
from app.services.meal_state import find_or_create_meal
from app.services.nutrition import refresh_daily
from app.models.enums import PhotoStatus

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def _process_photo(photo_id: str, user_id: str, compressed: bytes, source: str):
    """Background task: analyze photo and create/update meal."""
    try:
        sb = get_supabase_client()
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
        logger.info("Photo %s: %s meal %s — %s", photo_id, action, meal_id, result.get("dish_name"))
    except Exception as e:
        logger.error("Photo %s processing failed: %s", photo_id, type(e).__name__)
        try:
            sb = get_supabase_client()
            sb.table("photos").update({"status": PhotoStatus.FAILED}).eq("id", photo_id).execute()
        except Exception as e:
            logger.error("Photo %s: could not mark FAILED: %s", photo_id, type(e).__name__)
        return

    # The photo is already COMPLETE at this point — a nutrition_daily refresh
    # failure (transient DB error, missing profile, etc.) must be logged, not
    # surfaced as a failed upload, so it gets its own try/except rather than
    # sharing the block above.
    try:
        refresh_daily(user_id, datetime.now(timezone.utc).date())
    except Exception as e:
        logger.warning("Photo %s: nutrition_daily refresh failed: %s", photo_id, type(e).__name__)


def _insert_photo_row(
    photo_id: str,
    user_id: str,
    storage_path: str,
    original_size: int,
    compressed_size: int,
    width: int,
    height: int,
):
    sb = get_supabase_client()
    sb.table("photos").insert({
        "id": photo_id,
        "user_id": user_id,
        "storage_path": storage_path,
        "status": PhotoStatus.PENDING,
        "original_size_bytes": original_size,
        "compressed_size_bytes": compressed_size,
        "exif_stripped": True,
        "width": width,
        "height": height,
    }).execute()


@router.post("")
async def upload_photo(
    background_tasks: BackgroundTasks,
    photo: UploadFile = File(...),
    user: dict = Depends(resolve_upload_auth),
):
    image_bytes = await photo.read()
    original_size = len(image_bytes)
    if original_size > MAX_UPLOAD_BYTES:
        raise AppException(413, "Image too large")

    try:
        compressed, width, height = await run_in_threadpool(strip_exif_and_compress, image_bytes)
    except (UnidentifiedImageError, OSError):
        raise AppException(400, "Invalid image")
    compressed_size = len(compressed)

    photo_id = str(uuid.uuid4())
    storage_path = await run_in_threadpool(upload_to_storage, user["id"], photo_id, compressed)

    await run_in_threadpool(
        _insert_photo_row,
        photo_id,
        user["id"],
        storage_path,
        original_size,
        compressed_size,
        width,
        height,
    )

    # jwt callers upload from phone/web; device_key callers are necklace hardware.
    # meals.source has a DB check constraint of necklace|phone|manual|web, so a
    # raw "jwt" or "device_key" value must never be passed through as-is.
    source = "necklace" if user.get("source") == "device_key" else "phone"

    background_tasks.add_task(_process_photo, photo_id, user["id"], compressed, source)

    return {"status": "accepted", "photo_id": photo_id}
