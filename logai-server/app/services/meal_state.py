"""Meal state tracking — deduplication and portion updates.
Ported from server.py:309-341, redesigned for Supabase."""
import logging
from datetime import datetime, timezone, timedelta
from app.core.supabase import get_supabase_client
from app.models.enums import EpisodeState, MealSource, MealState
from app.services.nutrition import refresh_daily

logger = logging.getLogger(__name__)

DUPLICATE_WINDOW_MINUTES = 20
PORTION_INCREASE_THRESHOLD = 15

VALID_DETECTION_METHODS = {"packaged_brand", "visual_estimate", "manual"}

NUTRITION_FIELDS = (
    "calories", "protein_g", "carbs_g", "fat_g",
    "fiber_g", "sugar_g", "sodium_mg", "water_ml",
)
NUTRITION_MAX = 100000
DEFAULT_DISH_NAME = "unknown"


def _clamped_int(value, default: int, lo: int, hi: int) -> int:
    # bool is an int subclass; True/False are not meaningful nutrition values.
    if isinstance(value, bool):
        return default
    try:
        ivalue = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, ivalue))


def _clamped_float(value, default: float, lo: float, hi: float) -> float:
    # bool is an int subclass; True/False are not meaningful numeric values.
    if isinstance(value, bool):
        return default
    try:
        fvalue = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if fvalue != fvalue:  # NaN never compares, so clamp it explicitly
        return default
    return max(lo, min(hi, fvalue))


def _sanitize_dish_name(value) -> str:
    if not isinstance(value, str):
        return DEFAULT_DISH_NAME
    stripped = value.strip()
    return stripped or DEFAULT_DISH_NAME


def _sanitize_brand(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "null":
        return None
    return text


def _sanitize_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1"}
    # ints/None/other garbage: only a literal truthy int counts, never a str
    return value == 1 if isinstance(value, int) else False


def _sanitize_analysis(analysis: dict) -> dict:
    """Coerce LLM analysis output into values that satisfy the meal_items
    DB constraints and the rest of the pipeline: dish_name is a non-empty
    str, every nutrition field is a 0..100000 integer, is_liquid is a bool,
    brand is None or a str, portion_eaten_percent and confidence_percent are
    0-100 integers, detection_method is one of a fixed whitelist. Garbage
    or out-of-range values fall back to a safe default instead of hitting
    the DB and raising a check-constraint / type error."""
    sanitized = dict(analysis)

    sanitized["dish_name"] = _sanitize_dish_name(analysis.get("dish_name"))
    sanitized["brand"] = _sanitize_brand(analysis.get("brand"))
    sanitized["is_liquid"] = _sanitize_bool(analysis.get("is_liquid", False))
    for field in NUTRITION_FIELDS:
        sanitized[field] = _clamped_int(analysis.get(field, 0), default=0, lo=0, hi=NUTRITION_MAX)

    sanitized["portion_eaten_percent"] = _clamped_int(
        analysis.get("portion_eaten_percent", 100), default=100, lo=0, hi=100
    )
    sanitized["confidence_percent"] = _clamped_int(
        analysis.get("confidence_percent", 0), default=0, lo=0, hi=100
    )

    detection_method = analysis.get("detection_method")
    if detection_method not in VALID_DETECTION_METHODS:
        detection_method = "visual_estimate"
    sanitized["detection_method"] = detection_method

    return sanitized


def find_or_create_meal(user_id: str, dish_name: str, source: str, analysis: dict) -> tuple[str, str]:
    """Find active meal with same dish in window, or create new.
    Returns (meal_id, action) where action is 'created', 'updated', or 'duplicate'."""
    analysis = _sanitize_analysis(analysis)
    # Compare and store the sanitized name, never the raw caller-supplied one.
    dish_name = analysis["dish_name"]
    sb = get_supabase_client()
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=DUPLICATE_WINDOW_MINUTES)).isoformat()

    # Check for active meal with same dish in the dedup window
    active = (
        sb.table("meals")
        .select("id, total_calories")
        .eq("user_id", user_id)
        .eq("state", MealState.ACTIVE)
        .is_("deleted_at", "null")
        .gte("started_at", cutoff)
        .execute()
    )

    if active.data:
        meal_id = active.data[0]["id"]
        # Check if this dish already exists in the meal
        existing_items = (
            sb.table("meal_items")
            .select("id, dish_name, portion_eaten_percent")
            .eq("meal_id", meal_id)
            .execute()
        )
        for item in existing_items.data:
            if (item.get("dish_name") or "").lower() == dish_name.lower():
                old_portion = item["portion_eaten_percent"]
                new_portion = analysis.get("portion_eaten_percent", 100)
                if new_portion - old_portion >= PORTION_INCREASE_THRESHOLD:
                    # Update portion
                    sb.table("meal_items").update({
                        "portion_eaten_percent": new_portion,
                        "calories": analysis.get("calories", 0),
                        "protein_g": analysis.get("protein_g", 0),
                        "carbs_g": analysis.get("carbs_g", 0),
                        "fat_g": analysis.get("fat_g", 0),
                    }).eq("id", item["id"]).execute()
                    _recalculate_meal_totals(meal_id)
                    return meal_id, "updated"
                return meal_id, "duplicate"

        # Different dish in same active meal — add as new item
        _insert_meal_item(meal_id, analysis)
        _recalculate_meal_totals(meal_id)
        return meal_id, "created"

    # No active meal — create new
    new_meal = (
        sb.table("meals")
        .insert({
            "user_id": user_id,
            "state": MealState.ACTIVE,
            "source": source,
            "total_calories": analysis.get("calories", 0),
            "total_protein_g": analysis.get("protein_g", 0),
            "total_carbs_g": analysis.get("carbs_g", 0),
            "total_fat_g": analysis.get("fat_g", 0),
        })
        .execute()
    )
    meal_id = new_meal.data[0]["id"]
    _insert_meal_item(meal_id, analysis)
    return meal_id, "created"


def _insert_meal_item(meal_id: str, analysis: dict) -> str | None:
    """Insert one item; returns its id when the insert echoed the row."""
    sb = get_supabase_client()
    res = sb.table("meal_items").insert({
        "meal_id": meal_id,
        "dish_name": analysis.get("dish_name") or DEFAULT_DISH_NAME,
        "brand": analysis.get("brand"),
        "portion_eaten_percent": analysis.get("portion_eaten_percent", 100),
        "calories": analysis.get("calories", 0),
        "protein_g": analysis.get("protein_g", 0),
        "carbs_g": analysis.get("carbs_g", 0),
        "fat_g": analysis.get("fat_g", 0),
        "fiber_g": analysis.get("fiber_g", 0),
        "sugar_g": analysis.get("sugar_g", 0),
        "sodium_mg": analysis.get("sodium_mg", 0),
        "water_ml": analysis.get("water_ml", 0),
        "portion_size": analysis.get("portion_size"),
        "is_liquid": analysis.get("is_liquid", False),
        "confidence": (analysis.get("confidence_percent", 0) or 0) / 100.0,
        "detection_method": analysis.get("detection_method", "visual_estimate"),
        "nutrition_source": analysis.get("nutrition_source"),
        "food_ref_id": analysis.get("food_ref_id"),
        "grams": analysis.get("grams"),
    }).execute()
    rows = res.data if res is not None else None
    return str(rows[0]["id"]) if rows and rows[0].get("id") is not None else None


def _recalculate_meal_totals(meal_id: str):
    sb = get_supabase_client()
    items = sb.table("meal_items").select("calories, protein_g, carbs_g, fat_g").eq("meal_id", meal_id).execute()
    totals = {
        "total_calories": sum(i.get("calories", 0) or 0 for i in items.data),
        "total_protein_g": sum(i.get("protein_g", 0) or 0 for i in items.data),
        "total_carbs_g": sum(i.get("carbs_g", 0) or 0 for i in items.data),
        "total_fat_g": sum(i.get("fat_g", 0) or 0 for i in items.data),
    }
    sb.table("meals").update(totals).eq("id", meal_id).execute()


# --- episode meals (auto-log + review/edit) --------------------------------------

# An episode can own a meal only while it is analyzed (auto-logged) or
# confirmed (reviewed); a dismissed episode never gets one.
LOGGABLE_EPISODE_STATES = (EpisodeState.ANALYZED, EpisodeState.CONFIRMED)


def episode_item_payload(item: dict) -> dict:
    """One sanitized analysis cart item -> the dict _insert_meal_item expects,
    at the item's own consumed fraction and nutrition_consumed."""
    consumed = item.get("nutrition_consumed") or {}
    fraction = float(item.get("consumed_fraction") or 0.0)
    full_grams = float(item.get("portion_grams_start") or 0)
    return {
        "dish_name": item.get("dish_name") or DEFAULT_DISH_NAME,
        "brand": item.get("brand"),
        "portion_eaten_percent": int(round(fraction * 100)),
        **{field: int(consumed.get(field, 0) or 0) for field in NUTRITION_FIELDS},
        "detection_method": str(item.get("detection_method") or "visual_estimate"),
        "portion_size": str(item.get("portion_size_start") or ""),
        "is_liquid": bool(item.get("is_liquid", False)),
        "confidence_percent": int(round(float(item.get("consumed_confidence") or 0.0) * 100)),
        "nutrition_source": item.get("nutrition_source"),
        "food_ref_id": item.get("food_ref_id"),
        # meal_items rows hold what was eaten, so grams are the eaten share
        "grams": round(full_grams * fraction, 1) if full_grams > 0 else None,
    }


def soft_delete_meal(meal_id: str) -> None:
    sb = get_supabase_client()
    sb.table("meals").update({"deleted_at": datetime.now(timezone.utc).isoformat()}).eq("id", meal_id).execute()


def replace_meal_items(meal_id: str, items: list[dict]) -> None:
    """Swap a meal's items for `items` and recompute its totals.

    The new rows go in before the old ones are removed, so a failure while
    inserting deletes only what this call added and the meal keeps its
    previous items; the error is re-raised."""
    sb = get_supabase_client()
    old = sb.table("meal_items").select("id").eq("meal_id", meal_id).execute()
    old_ids = [str(row["id"]) for row in (old.data or [])] if old is not None else []
    new_ids: list[str | None] = []
    try:
        for item in items:
            new_ids.append(_insert_meal_item(meal_id, item))
    except Exception as e:
        added = [i for i in new_ids if i]
        logger.warning("Meal %s: item insert failed (%s); removing %d new item(s)", meal_id, type(e).__name__, len(added))
        if added:
            try:
                sb.table("meal_items").delete().in_("id", added).execute()
            except Exception as cleanup:  # noqa: BLE001 - never mask the original error
                logger.error("Meal %s: item rollback failed: %s", meal_id, type(cleanup).__name__)
        raise
    if old_ids:
        sb.table("meal_items").delete().in_("id", old_ids).execute()
    _recalculate_meal_totals(meal_id)


def _utc_date(value):
    return datetime.fromisoformat(str(value)).astimezone(timezone.utc).date()


def refresh_daily_quietly(user_id: str, started_at) -> None:
    """refresh_daily for the UTC day of `started_at`; the aggregate never
    fails the write that triggered it."""
    try:
        refresh_daily(user_id, _utc_date(started_at))
    except Exception as e:  # noqa: BLE001
        logger.warning("nutrition_daily refresh failed: %s", type(e).__name__)


def log_episode_meal(episode: dict, items: list[dict]) -> str | None:
    """Write an episode's meal: auto-log after finalize, and every later
    review/edit via confirm.

    If the episode already links a meal, its items are replaced (the meal id
    never changes, so an edit can't duplicate the meal). Otherwise the meal
    and its items are inserted and linked to the episode with a conditional
    update (meal_id still null, state analyzed/confirmed) before the photos
    are pointed at it. Either way that day's nutrition_daily is refreshed.

    Returns the meal id, or None when the link lost a race (the episode was
    dismissed or another request linked a meal first); the meal created
    here is then soft-deleted, never left live. Any other failure after the
    meal insert also soft-deletes it and re-raises."""
    sb = get_supabase_client()
    meal_id = episode.get("meal_id")
    if meal_id:
        meal_id = str(meal_id)
        replace_meal_items(meal_id, items)
        # A live meal (written while the episode was open) is still `active`;
        # the final analysis closes it. Idempotent for confirm edits.
        sb.table("meals").update({
            "state": MealState.CLOSED,
            "closed_at": episode.get("closed_at") or episode.get("last_food_at") or episode.get("opened_at"),
        }).eq("id", meal_id).eq("state", MealState.ACTIVE).execute()
    else:
        opened_at = episode.get("opened_at")
        meal = sb.table("meals").insert({
            "user_id": episode["user_id"],
            "state": MealState.CLOSED,
            "source": episode.get("source") or MealSource.NECKLACE,
            "started_at": opened_at,
            "closed_at": episode.get("closed_at") or episode.get("last_food_at") or opened_at,
        }).execute()
        meal_id = str(meal.data[0]["id"])
        try:
            for item in items:
                _insert_meal_item(meal_id, item)
            _recalculate_meal_totals(meal_id)
            linked = (
                sb.table("eating_episodes")
                .update({"meal_id": meal_id})
                .eq("id", episode["id"])
                .is_("meal_id", "null")
                .in_("state", [str(s) for s in LOGGABLE_EPISODE_STATES])
                .execute()
            )
        except Exception as e:
            logger.warning("Episode %s: meal write failed (%s); soft-deleting it", episode["id"], type(e).__name__)
            try:
                soft_delete_meal(meal_id)
            except Exception as cleanup:  # noqa: BLE001 - never mask the original error
                logger.error("Episode %s: meal rollback failed: %s", episode["id"], type(cleanup).__name__)
            raise
        if not (linked.data if linked is not None else None):
            soft_delete_meal(meal_id)
            return None
        try:
            sb.table("photos").update({"meal_id": meal_id}).eq("episode_id", episode["id"]).execute()
        except Exception as e:  # noqa: BLE001 - the meal is already linked; don't make callers retry it
            logger.warning("Episode %s: pointing photos at meal failed: %s", episode["id"], type(e).__name__)

    refresh_daily_quietly(episode["user_id"], episode["opened_at"])
    return meal_id


# --- live meals (provisional, while an episode is still open) -----------------

def live_item_payload(item: dict) -> dict:
    """A live-meal item counts what is on the plate (the full portion): the
    eaten share is unknown until the episode closes, and an early frame would
    otherwise read as ~0 kcal. The final analysis replaces it with the eaten
    share."""
    full = item.get("nutrition_full_portion") or item.get("nutrition_consumed") or {}
    return episode_item_payload({
        **item,
        "consumed_fraction": 1.0,
        "nutrition_consumed": full,
        "consumed_confidence": item.get("consumed_confidence") or 0.5,
    })


def log_live_meal(episode: dict, items: list[dict]) -> str | None:
    """Create or update an open episode's provisional meal (state=active).

    Only ever writes while the episode is still `open`: the link is a
    conditional update on state=open and meal_id null, and an update re-checks
    the state first, so a live write never lands on a finalized meal (finalize
    runs EPISODE_IDLE_MINUTES after the last food frame, long after the last
    live write). Returns the meal id, or None when the episode is no longer
    open / the link lost a race."""
    sb = get_supabase_client()
    current = (
        sb.table("eating_episodes").select("id, state, meal_id")
        .eq("id", episode["id"]).limit(1).execute()
    )
    row = current.data[0] if current is not None and current.data else None
    if row is None or row.get("state") != EpisodeState.OPEN:
        return None

    meal_id = row.get("meal_id")
    if meal_id:
        meal_id = str(meal_id)
        replace_meal_items(meal_id, items)
    else:
        meal = sb.table("meals").insert({
            "user_id": episode["user_id"],
            "state": MealState.ACTIVE,
            "source": episode.get("source") or MealSource.NECKLACE,
            "started_at": episode.get("opened_at"),
        }).execute()
        meal_id = str(meal.data[0]["id"])
        try:
            for item in items:
                _insert_meal_item(meal_id, item)
            _recalculate_meal_totals(meal_id)
            linked = (
                sb.table("eating_episodes")
                .update({"meal_id": meal_id})
                .eq("id", episode["id"])
                .is_("meal_id", "null")
                .eq("state", EpisodeState.OPEN)
                .execute()
            )
        except Exception:
            try:
                soft_delete_meal(meal_id)
            except Exception as cleanup:  # noqa: BLE001
                logger.error("Episode %s: live meal rollback failed: %s", episode["id"], type(cleanup).__name__)
            raise
        if not (linked.data if linked is not None else None):
            soft_delete_meal(meal_id)
            return None
    try:
        sb.table("photos").update({"meal_id": meal_id}).eq("episode_id", episode["id"]).execute()
    except Exception as e:  # noqa: BLE001
        logger.warning("Episode %s: pointing photos at live meal failed: %s", episode["id"], type(e).__name__)
    refresh_daily_quietly(episode["user_id"], episode["opened_at"])
    return meal_id


def drop_live_meal(episode: dict) -> None:
    """The episode turned out not to be a meal (too few frames, or the final
    analysis says the wearer was not eating): soft-delete its live meal and
    unlink it, so a later manual confirm creates a fresh meal instead of
    editing a deleted one."""
    meal_id = episode.get("meal_id")
    if not meal_id:
        return
    sb = get_supabase_client()
    soft_delete_meal(str(meal_id))
    sb.table("eating_episodes").update({"meal_id": None}).eq("id", episode["id"]).eq("meal_id", str(meal_id)).execute()
    sb.table("photos").update({"meal_id": None}).eq("meal_id", str(meal_id)).execute()
    refresh_daily_quietly(episode["user_id"], episode["opened_at"])
