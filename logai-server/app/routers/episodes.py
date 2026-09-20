"""Eating-episode API: the analyzed "cart" the wearer reviews, plus the
confirm / dismiss / close actions and the cron-driven stale-episode closer.

Every owner route scopes its episode lookup by the JWT's user id, so a
foreign or unknown episode is indistinguishable from a missing one (404).
State transitions are conditional updates mirroring app.services.episodes:
an update that matches no row means another request got there first (409).

Confirmation writes one episode_confirmations row whose `final_items` is the
labeled example the eval harness consumes (see the B4 brief for its shape):
model items keep their cart `index`, carry `model_consumed_fraction` so an
override is measurable, and user-added items have `index: null`.
"""
import hmac
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query
from postgrest.exceptions import APIError

from app.core.config import settings
from app.core.exceptions import AppException
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.models.enums import EpisodeState, MealSource, MealState
from app.models.schemas import (
    EpisodeAnalysisSummary,
    EpisodeCartItem,
    EpisodeConfirmationView,
    EpisodeConfirmRequest,
    EpisodeDetail,
    EpisodeDismissRequest,
    EpisodeFrame,
    EpisodeListResponse,
    EpisodeSummary,
)
from app.services.episode_analysis import derive_consumed, snap_fraction
from app.services.episodes import (
    ANALYSES_TABLE,
    EPISODES_TABLE,
    PHOTOS_TABLE,
    _is_unique_violation,
    _parse_ts,
    _sampled_photo_rows,
    close_episode,
    close_stale_episodes,
    finalize_episode,
)
from app.services.meal_state import (
    NUTRITION_FIELDS,
    _insert_meal_item,
    _recalculate_meal_totals,
)
from app.services.nutrition import refresh_daily
from app.utils.storage import MEAL_PHOTOS_BUCKET

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/episodes", tags=["episodes"])

CONFIRMATIONS_TABLE = "episode_confirmations"
MEALS_TABLE = "meals"
SIGNED_URL_TTL_SECONDS = 3600

SOURCE_MODEL = "model"
SOURCE_USER = "user"
DETECTION_MANUAL = "manual"

ANALYSIS_SUMMARY_COLUMNS = "id, provider, model, prompt_version, latency_ms, cost_usd, parsed, error"


# --- helpers -------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _opt_str(value) -> str | None:
    return None if value is None else str(value)


def _opt_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _load_owned_episode(sb, episode_id: str, user_id: str) -> dict:
    res = (
        sb.table(EPISODES_TABLE)
        .select("*")
        .eq("id", episode_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
    )
    rows = res.data if res is not None else None
    if not rows:
        raise AppException(404, "Episode not found")
    return rows[0]


def _load_confirmation(sb, episode_id: str) -> dict | None:
    """The wearer's confirmation/dismissal row, if one exists. Ownership is
    already established by _load_owned_episode, so this is scoped only by
    episode_id (unique per episode)."""
    res = (
        sb.table(CONFIRMATIONS_TABLE)
        .select("final_items, removed_item_indexes, adjusted, dismiss_reason, confirmed_at")
        .eq("episode_id", episode_id)
        .limit(1)
        .execute()
    )
    rows = res.data if res is not None else None
    return rows[0] if rows else None


def _confirmation_view(row: dict | None) -> EpisodeConfirmationView | None:
    if row is None:
        return None
    return EpisodeConfirmationView(
        final_items=list(row.get("final_items") or []),
        removed_item_indexes=list(row.get("removed_item_indexes") or []),
        adjusted=bool(row.get("adjusted", False)),
        dismiss_reason=_opt_str(row.get("dismiss_reason")),
        confirmed_at=str(row.get("confirmed_at") or ""),
    )


def _load_analyses(sb, episode_id: str) -> list[dict]:
    res = (
        sb.table(ANALYSES_TABLE)
        .select(ANALYSIS_SUMMARY_COLUMNS)
        .eq("episode_id", episode_id)
        .order("created_at")
        .execute()
    )
    return list(res.data or []) if res is not None else []


def _load_analyses_by_id(sb, analysis_ids: list[str]) -> dict[str, dict]:
    if not analysis_ids:
        return {}
    res = sb.table(ANALYSES_TABLE).select("id, parsed").in_("id", analysis_ids).execute()
    rows = list(res.data or []) if res is not None else []
    return {str(row["id"]): row for row in rows}


def _parsed_items(analysis: dict | None) -> list[dict]:
    parsed = (analysis or {}).get("parsed")
    if not isinstance(parsed, dict):
        return []
    items = parsed.get("items")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _parsed_field(analysis: dict | None, key: str, default=None):
    parsed = (analysis or {}).get("parsed")
    if not isinstance(parsed, dict):
        return default
    value = parsed.get(key)
    return default if value is None else value


def _signed_url_of(entry) -> str | None:
    if not isinstance(entry, dict):
        return None
    return entry.get("signedURL") or entry.get("signedUrl") or None


def _signed_urls(sb, paths: list[str]) -> dict[str, str]:
    """One batch signing call; {storage_path: url}. A signing failure leaves
    every URL None rather than failing the whole request — the cart is still
    reviewable without thumbnails."""
    paths = [p for p in paths if p]
    if not paths:
        return {}
    try:
        entries = sb.storage.from_(MEAL_PHOTOS_BUCKET).create_signed_urls(paths, SIGNED_URL_TTL_SECONDS)
    except Exception as e:  # noqa: BLE001 - storage errors may echo paths
        logger.warning("Signed URL batch failed: %s", type(e).__name__)
        return {}
    out: dict[str, str] = {}
    entries = list(entries or [])
    for i, entry in enumerate(entries):
        url = _signed_url_of(entry)
        if not url:
            continue
        path = entry.get("path") if isinstance(entry, dict) else None
        if not path and len(entries) == len(paths):
            path = paths[i]
        if path:
            out[str(path)] = url
    return out


def _summary(episode: dict, item_count: int, thumbnail_url: str | None) -> EpisodeSummary:
    return EpisodeSummary(
        id=str(episode["id"]),
        state=str(episode.get("state") or ""),
        opened_at=str(episode.get("opened_at") or ""),
        last_food_at=str(episode.get("last_food_at") or episode.get("opened_at") or ""),
        closed_at=_opt_str(episode.get("closed_at")),
        frame_count=int(episode.get("frame_count") or 0),
        wearer_eating=episode.get("wearer_eating"),
        wearer_confidence=_opt_float(episode.get("wearer_confidence")),
        item_count=item_count,
        thumbnail_url=thumbnail_url,
        meal_id=_opt_str(episode.get("meal_id")),
    )


def _analysis_summary(row: dict) -> EpisodeAnalysisSummary:
    latency = row.get("latency_ms")
    return EpisodeAnalysisSummary(
        id=str(row["id"]),
        provider=str(row.get("provider") or ""),
        model=str(row.get("model") or ""),
        prompt_version=str(row.get("prompt_version") or ""),
        latency_ms=int(latency) if latency is not None else None,
        cost_usd=_opt_float(row.get("cost_usd")),
        wearer_eating=_parsed_field(row, "wearer_eating"),
        item_count=len(_parsed_items(row)),
        error=_opt_str(row.get("error")),
    )


def _cart_item(index: int, item: dict) -> EpisodeCartItem:
    return EpisodeCartItem(
        index=index,
        dish_name=str(item.get("dish_name") or "unknown"),
        brand=item.get("brand"),
        is_liquid=bool(item.get("is_liquid", False)),
        detection_method=str(item.get("detection_method") or "visual_estimate"),
        portion_size_start=str(item.get("portion_size_start") or ""),
        consumed_fraction=float(item.get("consumed_fraction") or 0.0),
        consumed_confidence=float(item.get("consumed_confidence") or 0.0),
        consumed_evidence=str(item.get("consumed_evidence") or ""),
        nutrition_full_portion=item.get("nutrition_full_portion") or {},
        nutrition_consumed=item.get("nutrition_consumed") or {},
    )


def _primary_of(episode: dict, analyses: list[dict]) -> dict | None:
    primary_id = episode.get("primary_analysis_id")
    if primary_id is None:
        return None
    for row in analyses:
        if str(row.get("id")) == str(primary_id):
            return row
    return None


# --- cron ----------------------------------------------------------------------
# Declared before any /{episode_id} route so "close-stale" is never parsed as
# an episode id.

@router.post("/close-stale")
def close_stale(
    background_tasks: BackgroundTasks,
    x_cron_secret: str = Header(default=""),
):
    """Cron fallback: close idle open episodes and re-finalize closed ones
    whose analysis is still pending. Authenticated by a shared secret, not
    a user JWT."""
    expected = settings.cron_secret
    if not expected:
        raise AppException(503, "Cron secret not configured")
    if not hmac.compare_digest(x_cron_secret.encode(), expected.encode()):
        raise AppException(403, "Forbidden")

    result = close_stale_episodes(_now())
    for episode_id in list(result.get("closed", [])) + list(result.get("retry", [])):
        background_tasks.add_task(finalize_episode, episode_id)
    return result


# --- reads ---------------------------------------------------------------------

@router.get("", response_model=EpisodeListResponse)
def list_episodes(
    state: EpisodeState = Query(default=EpisodeState.ANALYZED),
    limit: int = Query(default=20, ge=1, le=100),
    user: dict = Depends(get_current_user),
):
    sb = get_supabase_client()
    res = (
        sb.table(EPISODES_TABLE)
        .select("*")
        .eq("user_id", user["id"])
        .eq("state", str(state))
        .order("opened_at", desc=True)
        .limit(limit)
        .execute()
    )
    episodes = list(res.data or []) if res is not None else []

    # Thumbnails: first sampled frame per episode, one photos query, one
    # batch signing call.
    thumb_photo_id: dict[str, str] = {}
    for episode in episodes:
        sampled = episode.get("sampled_photo_ids") or []
        if sampled:
            thumb_photo_id[str(episode["id"])] = str(sampled[0])
    photo_rows = _sampled_photo_rows(sb, list(dict.fromkeys(thumb_photo_id.values())))
    path_of_photo = {str(row["id"]): row.get("storage_path") for row in photo_rows}
    urls = _signed_urls(sb, [p for p in path_of_photo.values() if p])

    primary_ids = [str(e["primary_analysis_id"]) for e in episodes if e.get("primary_analysis_id")]
    analyses_by_id = _load_analyses_by_id(sb, list(dict.fromkeys(primary_ids)))

    summaries = []
    for episode in episodes:
        eid = str(episode["id"])
        path = path_of_photo.get(thumb_photo_id.get(eid, ""))
        thumbnail = urls.get(path) if path else None
        primary = analyses_by_id.get(str(episode.get("primary_analysis_id") or ""))
        summaries.append(_summary(episode, len(_parsed_items(primary)), thumbnail))
    return EpisodeListResponse(episodes=summaries)


@router.get("/{episode_id}", response_model=EpisodeDetail)
def get_episode_detail(episode_id: uuid.UUID, user: dict = Depends(get_current_user)):
    sb = get_supabase_client()
    eid = str(episode_id)
    episode = _load_owned_episode(sb, eid, user["id"])

    sampled_ids = [str(x) for x in episode.get("sampled_photo_ids") or []]
    photo_rows = {str(row["id"]): row for row in _sampled_photo_rows(sb, sampled_ids)}
    ordered_rows = [photo_rows[pid] for pid in sampled_ids if pid in photo_rows]
    urls = _signed_urls(sb, [row.get("storage_path") for row in ordered_rows])
    frames = [
        EpisodeFrame(
            photo_id=str(row["id"]),
            taken_at=str(row.get("created_at") or ""),
            url=urls.get(row.get("storage_path") or ""),
        )
        for row in ordered_rows
    ]

    analyses = _load_analyses(sb, eid)
    primary = _primary_of(episode, analyses)
    items = _parsed_items(primary)
    confirmation = _load_confirmation(sb, eid)

    summary = _summary(episode, len(items), frames[0].url if frames else None)
    return EpisodeDetail(
        **summary.model_dump(),
        frames=frames,
        cart=[_cart_item(i, item) for i, item in enumerate(items)],
        wearer_evidence=str(_parsed_field(primary, "wearer_evidence", "") or ""),
        episode_notes=str(_parsed_field(primary, "episode_notes", "") or ""),
        provider=_opt_str(primary.get("provider")) if primary else None,
        model=_opt_str(primary.get("model")) if primary else None,
        prompt_version=_opt_str(primary.get("prompt_version")) if primary else None,
        analyses=[_analysis_summary(row) for row in analyses],
        confirmation=_confirmation_view(confirmation),
    )


# --- confirm / dismiss ---------------------------------------------------------

def _build_final_items(body: EpisodeConfirmRequest, model_items: list[dict]) -> tuple[list[dict], list[int], bool]:
    """Turn the request into (final_items, removed_item_indexes, adjusted).

    Model items the request does not mention are kept as the model saw them
    (confirming an untouched cart is the common case). Removal, a renamed
    item, a fraction that differs from the cart's pre-selected step
    (snap_fraction of the model's value — the UI can only submit those
    steps, so the snap itself is not a wearer decision) and any added item
    mark the confirmation `adjusted`. `model_consumed_fraction` is stored
    unsnapped so the eval can measure the raw model against the wearer."""
    decisions: dict[int, object] = {}
    for item in body.items:
        if item.index >= len(model_items):
            raise AppException(422, "Item index out of range")
        if item.index in decisions:
            raise AppException(422, "Duplicate item index")
        decisions[item.index] = item

    final_items: list[dict] = []
    removed: list[int] = []
    adjusted = False

    for index, src in enumerate(model_items):
        decision = decisions.get(index)
        if decision is not None and not decision.keep:
            removed.append(index)
            adjusted = True
            continue

        model_fraction = float(src.get("consumed_fraction") or 0.0)
        model_dish = str(src.get("dish_name") or "unknown")
        fraction = model_fraction
        dish_name = model_dish
        if decision is not None:
            if decision.consumed_fraction is not None:
                fraction = float(decision.consumed_fraction)
            if decision.dish_name is not None:
                dish_name = decision.dish_name.strip() or model_dish
        # Echoing the model's raw fraction or the cart's snapped step is
        # acceptance; anything else is a wearer override.
        fraction_overridden = fraction != model_fraction and fraction != snap_fraction(model_fraction)
        if fraction_overridden or dish_name != model_dish:
            adjusted = True

        final_items.append({
            "source": SOURCE_MODEL,
            "index": index,
            "dish_name": dish_name,
            "brand": src.get("brand"),
            "consumed_fraction": fraction,
            "model_consumed_fraction": model_fraction,
            "nutrition_consumed": derive_consumed(src.get("nutrition_full_portion") or {}, fraction),
            "detection_method": str(src.get("detection_method") or "visual_estimate"),
        })

    for added in body.added_items:
        adjusted = True
        nutrition = {field: 0 for field in NUTRITION_FIELDS}
        nutrition.update({
            "calories": added.calories,
            "protein_g": added.protein_g,
            "carbs_g": added.carbs_g,
            "fat_g": added.fat_g,
        })
        final_items.append({
            "source": SOURCE_USER,
            "index": None,
            "dish_name": added.dish_name.strip(),
            "brand": None,
            "consumed_fraction": float(added.consumed_fraction),
            "model_consumed_fraction": None,
            "nutrition_consumed": nutrition,
            "detection_method": DETECTION_MANUAL,
        })

    return final_items, removed, adjusted


def _meal_item_payload(final: dict, model_items: list[dict]) -> dict:
    """Map one final_items entry onto the per-frame analysis dict shape that
    meal_state._insert_meal_item expects."""
    payload = {
        "dish_name": final["dish_name"],
        "brand": final.get("brand"),
        "portion_eaten_percent": int(round(float(final["consumed_fraction"]) * 100)),
        **{field: int(final["nutrition_consumed"].get(field, 0)) for field in NUTRITION_FIELDS},
        "detection_method": final["detection_method"],
    }
    if final["source"] == SOURCE_MODEL:
        src = model_items[final["index"]]
        payload.update({
            "portion_size": str(src.get("portion_size_start") or ""),
            "is_liquid": bool(src.get("is_liquid", False)),
            "confidence_percent": int(round(float(src.get("consumed_confidence") or 0.0) * 100)),
        })
    else:
        payload.update({
            "portion_size": DETECTION_MANUAL,
            "is_liquid": False,
            "confidence_percent": 100,
        })
    return payload


def _insert_confirmation(sb, row: dict) -> str | None:
    """Insert the confirmation row and return its id.

    episode_confirmations is unique per episode, so a second confirm or
    dismiss racing the first surfaces here as a conflict, not a 500."""
    try:
        res = sb.table(CONFIRMATIONS_TABLE).insert(row).execute()
    except APIError as e:
        if _is_unique_violation(e):
            raise AppException(409, "Episode already confirmed") from e
        raise
    rows = res.data if res is not None else None
    return str(rows[0]["id"]) if rows and rows[0].get("id") is not None else None


def _soft_delete_meal(sb, meal_id: str) -> None:
    sb.table(MEALS_TABLE).update({"deleted_at": _now().isoformat()}).eq("id", meal_id).execute()


def _roll_back_confirmation(sb, episode_id: str, confirmation_id: str | None, meal_id: str | None, exc: Exception) -> None:
    """Compensate for a failure after the confirmation row was inserted.

    The row is the concurrency claim, so leaving it behind would make every
    retry hit the unique constraint (409) while the episode stays analyzed.
    Remove it (and soft-delete a meal created in this call) so the wearer
    can simply retry. Only the exception type and the episode id are
    logged; a failed compensating write is logged too and never masks the
    original error."""
    logger.warning("Episode %s: %s after confirmation insert; rolling back", episode_id, type(exc).__name__)
    if meal_id is not None:
        try:
            _soft_delete_meal(sb, meal_id)
        except Exception as cleanup:  # noqa: BLE001
            logger.error("Episode %s: meal rollback failed: %s", episode_id, type(cleanup).__name__)
    try:
        query = sb.table(CONFIRMATIONS_TABLE).delete()
        if confirmation_id is not None:
            query = query.eq("id", confirmation_id)
        else:
            query = query.eq("episode_id", episode_id)
        query.execute()
    except Exception as cleanup:  # noqa: BLE001
        logger.error("Episode %s: confirmation rollback failed: %s", episode_id, type(cleanup).__name__)


@router.post("/{episode_id}/confirm")
def confirm_episode(
    episode_id: uuid.UUID,
    body: EpisodeConfirmRequest,
    user: dict = Depends(get_current_user),
):
    sb = get_supabase_client()
    eid = str(episode_id)
    episode = _load_owned_episode(sb, eid, user["id"])
    if episode.get("state") != EpisodeState.ANALYZED:
        raise AppException(409, "Episode is not in a confirmable state")

    primary_id = episode.get("primary_analysis_id")
    analysis = _load_analyses_by_id(sb, [str(primary_id)]).get(str(primary_id)) if primary_id else None
    if analysis is None:
        # analyzed => primary_analysis_id set is an invariant of finalize;
        # a missing row means the analysis was deleted under us.
        raise AppException(409, "Episode has no primary analysis")
    model_items = _parsed_items(analysis)

    final_items, removed, adjusted = _build_final_items(body, model_items)
    if not final_items:
        # Nothing eaten is a dismissal, not a confirmation: a confirmed
        # episode with an empty cart would be truth "wearer ate, no items".
        raise AppException(422, "Nothing to confirm — dismiss instead")

    confirmation_id = _insert_confirmation(sb, {
        "episode_id": eid,
        "user_id": user["id"],
        "analysis_id": str(primary_id),
        "final_items": final_items,
        "removed_item_indexes": removed,
        "adjusted": adjusted,
    })

    # Everything after the claim is compensated on failure (see
    # _roll_back_confirmation) so a transient DB error never bricks the
    # episode in `analyzed` with a confirmation row already present.
    meal_id: str | None = None
    try:
        opened_at = episode.get("opened_at")
        meal = sb.table(MEALS_TABLE).insert({
            "user_id": user["id"],
            "state": MealState.CLOSED,
            "source": episode.get("source") or MealSource.NECKLACE,
            "started_at": opened_at,
            "closed_at": episode.get("closed_at") or episode.get("last_food_at") or opened_at,
        }).execute()
        meal_id = str(meal.data[0]["id"])
        for final in final_items:
            _insert_meal_item(meal_id, _meal_item_payload(final, model_items))
        _recalculate_meal_totals(meal_id)

        res = (
            sb.table(EPISODES_TABLE)
            .update({"state": EpisodeState.CONFIRMED, "meal_id": meal_id})
            .eq("id", eid)
            .eq("state", EpisodeState.ANALYZED)
            .execute()
        )
        transitioned = bool(res.data) if res is not None else False
        if transitioned and meal_id is not None:
            # Link photos only once the episode is really confirmed, so a
            # lost race never leaves photos pointing at a soft-deleted meal.
            sb.table(PHOTOS_TABLE).update({"meal_id": meal_id}).eq("episode_id", eid).execute()
    except Exception as e:  # noqa: BLE001 - compensate, then let the 500 handler answer
        _roll_back_confirmation(sb, eid, confirmation_id, meal_id, e)
        raise

    if not transitioned:
        if meal_id is not None:
            # Don't leave a phantom meal in /meals/today for a lost race.
            _soft_delete_meal(sb, meal_id)
        raise AppException(409, "Episode is not in a confirmable state")

    try:
        refresh_daily(user["id"], _parse_ts(episode["opened_at"]).date())
    except Exception as e:  # noqa: BLE001 - never fail the confirm on the aggregate
        logger.warning("nutrition_daily refresh failed after episode confirm: %s", type(e).__name__)

    return {"status": "confirmed", "meal_id": meal_id, "kept": len(final_items)}


DISMISSABLE_STATES = (EpisodeState.ANALYZED, EpisodeState.CLOSED)


@router.post("/{episode_id}/dismiss")
def dismiss_episode(
    episode_id: uuid.UUID,
    body: EpisodeDismissRequest,
    user: dict = Depends(get_current_user),
):
    sb = get_supabase_client()
    eid = str(episode_id)
    episode = _load_owned_episode(sb, eid, user["id"])
    if episode.get("state") not in DISMISSABLE_STATES:
        raise AppException(409, "Episode is not in a dismissable state")

    primary_id = episode.get("primary_analysis_id")
    analysis = _load_analyses_by_id(sb, [str(primary_id)]).get(str(primary_id)) if primary_id else None
    model_items = _parsed_items(analysis)

    confirmation_id = _insert_confirmation(sb, {
        "episode_id": eid,
        "user_id": user["id"],
        "analysis_id": str(primary_id) if primary_id else None,
        "final_items": [],
        "removed_item_indexes": list(range(len(model_items))),
        "adjusted": True,
        "dismiss_reason": str(body.reason),
    })

    # A `closed` episode may become `analyzed` while the wearer is dismissing
    # it; either way the dismissal wins, and finalize's own conditional
    # updates then no-op.
    try:
        res = (
            sb.table(EPISODES_TABLE)
            .update({"state": EpisodeState.DISMISSED})
            .eq("id", eid)
            .in_("state", [str(s) for s in DISMISSABLE_STATES])
            .execute()
        )
    except Exception as e:  # noqa: BLE001 - compensate, then let the 500 handler answer
        _roll_back_confirmation(sb, eid, confirmation_id, None, e)
        raise
    if not (res.data if res is not None else None):
        raise AppException(409, "Episode is not in a dismissable state")
    return {"status": "dismissed"}


# --- close ---------------------------------------------------------------------

@router.post("/{episode_id}/close")
def close_episode_now(
    episode_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    user: dict = Depends(get_current_user),
):
    """Owner "Finish now": close the open episode and finalize it in the
    background instead of waiting for the idle window."""
    sb = get_supabase_client()
    eid = str(episode_id)
    episode = _load_owned_episode(sb, eid, user["id"])
    if episode.get("state") != EpisodeState.OPEN:
        raise AppException(409, "Episode is not in a closable state")

    closed = close_episode(eid, _now())
    if closed is None:
        raise AppException(409, "Episode is not in a closable state")
    background_tasks.add_task(finalize_episode, eid)
    return {"status": "closed", "frame_count": int(closed.get("frame_count") or 0)}
