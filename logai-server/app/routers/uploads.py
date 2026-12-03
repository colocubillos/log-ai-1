import logging
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile
from PIL import UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from app.core.exceptions import AppException
from app.core.security import get_current_user, resolve_upload_auth
from app.core.supabase import get_supabase_client
from app.services.image import strip_exif_and_compress, upload_to_storage, sharpness_score
from app.services.analysis import analyze_food, check_food_present
from app.services.episodes import (
    ACTION_ATTACHED,
    ACTION_OPENED,
    finalize_episode,
    handle_frame,
    update_live_meal,
)
from app.services.meal_state import find_or_create_meal
from app.services.nutrition import refresh_daily
from app.models.enums import PhotoStatus

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])

MAX_UPLOAD_BYTES = 20 * 1024 * 1024

Pipeline = Literal["legacy", "episode"]

UPLOAD_DESCRIPTION = (
    "Upload one photo. Device-key callers (necklace hardware) always go through "
    "the eating-episode pipeline. JWT callers default to the legacy one-photo-one-meal "
    "path; send the multipart form field `pipeline=episode` to push the frame through "
    "the episode pipeline instead (source `phone`), exactly as a necklace frame would be. "
    "`pipeline` is a form field on the multipart body, not a query parameter; device-key "
    "callers ignore it. Allowed values: `legacy` (default) | `episode`; anything else is a 422. "
    "The response echoes the pipeline that was actually used."
)


def _process_photo(
    photo_id: str,
    user_id: str,
    compressed: bytes,
    source: str,
    use_episodes: bool,
    food_positive: bool | None = None,
):
    """Background task.

    Episode frames (necklace hardware, or a signed-in caller that opted in with
    `pipeline=episode`) are not analyzed individually: a cheap food gate decides
    whether the frame joins the wearer's open eating episode, and the episode is
    analyzed as a whole once it closes (services.episodes). Legacy one-shot
    uploads keep the per-photo analyze -> meal path. `use_episodes` is decided
    by the caller (upload_photo); `source` is only recorded on the rows.
    `food_positive` is the food gate's answer when upload_photo already ran
    it (so the necklace hears it in the response); None runs it here."""
    closed_episode_id = None
    live_episode_id = None
    try:
        sb = get_supabase_client()
        sb.table("photos").update({"status": PhotoStatus.ANALYZING}).eq("id", photo_id).execute()

        if use_episodes:
            if food_positive is None:
                food_positive = check_food_present(compressed)
            outcome = handle_frame(
                user_id, photo_id, datetime.now(timezone.utc), food_positive, source=source
            )
            sb.table("photos").update({"status": PhotoStatus.COMPLETE}).eq("id", photo_id).execute()
            closed_episode_id = outcome.closed_episode_id
            if outcome.action in (ACTION_OPENED, ACTION_ATTACHED):
                live_episode_id = outcome.episode_id
            logger.info("Photo %s: %s episode %s", photo_id, outcome.action, outcome.episode_id)
        else:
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

    if use_episodes:
        # The frame is already COMPLETE; an episode that this frame closed is
        # finalized separately so a finalize failure never marks the photo
        # FAILED (the close-stale cron retries it).
        if closed_episode_id:
            try:
                finalize_episode(closed_episode_id)
            except Exception as e:
                logger.warning("Episode %s: finalize failed: %s", closed_episode_id, type(e).__name__)
        # Live meal: the dashboard shows food within seconds of the first
        # eating frame instead of after the episode closes. Never raises.
        if live_episode_id:
            update_live_meal(live_episode_id)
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
    sharpness: float,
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
        "sharpness": sharpness,
    }).execute()


@router.post("", description=UPLOAD_DESCRIPTION)
async def upload_photo(
    background_tasks: BackgroundTasks,
    photo: UploadFile = File(...),
    pipeline: Pipeline = Form(
        "legacy",
        description="`legacy` (default) or `episode`. Only honoured for JWT callers; "
        "device-key uploads always use the episode pipeline.",
    ),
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
    # Variance-of-Laplacian blur score, used to pick the frames an episode's
    # analysis will look at. Computed once here so it is stored with the row.
    sharpness = await run_in_threadpool(sharpness_score, compressed)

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
        round(sharpness, 3),
    )

    # jwt callers upload from phone/web; device_key callers are necklace hardware.
    # meals.source has a DB check constraint of necklace|phone|manual|web, so a
    # raw "jwt" or "device_key" value must never be passed through as-is.
    source = "necklace" if user.get("source") == "device_key" else "phone"
    # Necklace frames always join an eating episode; a signed-in caller can opt
    # in with pipeline=episode (the /capture page does) to exercise the same path
    # from a phone camera. eating_episodes.source and meals.source both accept
    # "phone", so the source stays truthful either way.
    use_episodes = source == "necklace" or pipeline == "episode"

    # Episode frames get the cheap food gate before the response, so the
    # necklace learns right away whether the wearer is eating (it switches
    # from motion-triggered shots to tracking on `eating: true`). A gate
    # failure answers null and the background task retries the gate.
    food_positive: bool | None = None
    if use_episodes:
        try:
            food_positive = await run_in_threadpool(check_food_present, compressed)
        except Exception as e:  # noqa: BLE001
            logger.warning("Photo %s: food gate failed in request: %s", photo_id, type(e).__name__)

    background_tasks.add_task(
        _process_photo, photo_id, user["id"], compressed, source, use_episodes, food_positive
    )

    return {
        "status": "accepted",
        "photo_id": photo_id,
        "pipeline": "episode" if use_episodes else "legacy",
        "eating": food_positive if use_episodes else None,
    }


@router.get("/latest")
def latest_upload(user: dict = Depends(get_current_user)):
    """When this user's newest photo arrived (any photo, food or not), or null
    if they never uploaded. Drives the app's device-status badge."""
    res = (
        get_supabase_client()
        .table("photos")
        .select("created_at")
        .eq("user_id", user["id"])
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    rows = (res.data or []) if res is not None else []
    return {"last_upload_at": rows[0]["created_at"] if rows else None}


@router.get("/recent")
def recent_uploads(limit: int = 48, user: dict = Depends(get_current_user)):
    """This user's newest photos (any photo, food or not), newest first, each
    with a short-lived signed URL. Lets the web dashboard show what the
    necklace is seeing even before a meal exists."""
    from app.routers.episodes import _signed_urls  # local: avoid an import cycle

    limit = max(1, min(limit, 100))
    res = (
        get_supabase_client()
        .table("photos")
        .select("id, created_at, storage_path, meal_id")
        .eq("user_id", user["id"])
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )
    rows = (res.data or []) if res is not None else []
    urls = _signed_urls(get_supabase_client(), [r.get("storage_path") for r in rows])
    return {
        "photos": [
            {
                "id": r["id"],
                "created_at": r.get("created_at"),
                "meal_id": r.get("meal_id"),
                "url": urls.get(r.get("storage_path") or ""),
            }
            for r in rows
        ]
    }
