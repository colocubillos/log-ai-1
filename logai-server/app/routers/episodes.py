"""Eating-episode API: the analyzed "cart" the wearer reviews, plus the
confirm / dismiss / close actions and the cron-driven stale-episode closer.

Every owner route scopes its episode lookup by the JWT's user id, so a
foreign or unknown episode is indistinguishable from a missing one (404).
State transitions are conditional updates mirroring app.services.episodes:
an update that matches no row means another request got there first (409).

A finished episode auto-logs its meal (services.episodes.finalize_episode);
confirm is the optional review that replaces that meal's items and may be
repeated, and dismiss soft-deletes it. Only confirm/dismiss write the one
episode_confirmations row per episode, whose `final_items` is the labeled
example the eval harness consumes (see the B4 brief for its shape):
model items keep their cart `index`, carry `model_consumed_fraction` so an
override is measurable, and user-added items have `index: null`.
"""
import hmac
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query

from app.core.config import settings
from app.core.exceptions import AppException
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from app.models.enums import EpisodeState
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
from app.services.nutrition_lookup import SOURCE_MANUAL, SOURCE_VLM, ground_items, scale_block
from app.services.episodes import (
    ANALYSES_TABLE,
    EPISODES_TABLE,
    _sampled_photo_rows,
    close_episode,
    close_stale_episodes,
    finalize_episode,
)
from app.services.meal_state import (
    NUTRITION_FIELDS,
    episode_item_payload,
    log_episode_meal,
    refresh_daily_quietly,
    soft_delete_meal,
)
from app.utils.storage import MEAL_PHOTOS_BUCKET

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/episodes", tags=["episodes"])

CONFIRMATIONS_TABLE = "episode_confirmations"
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
        portion_grams_start=float(item.get("portion_grams_start") or 0),
        nutrition_source=item.get("nutrition_source"),
        food_ref_name=item.get("food_ref_name"),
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

def _build_final_items(
    body: EpisodeConfirmRequest, model_items: list[dict], brand_hint: str | None = None,
) -> tuple[list[dict], list[int], bool]:
    """Turn the request into (final_items, removed_item_indexes, adjusted).

    Model items the request does not mention are kept as the model saw them
    (confirming an untouched cart is the common case). Removal, a renamed
    item, a fraction that differs from the cart's pre-selected step
    (snap_fraction of the model's value — the UI can only submit those
    steps, so the snap itself is not a wearer decision) and any added item
    mark the confirmation `adjusted`. `model_consumed_fraction` is stored
    unsnapped so the eval can measure the raw model against the wearer.

    A model item whose name, brand or grams changed is re-grounded in
    food_reference (a grams change on an unmatched item scales the model's
    numbers); an added item with grams, or with no calories, is looked up
    too. Untouched model items keep finalize's grounding."""
    decisions: dict[int, object] = {}
    for item in body.items:
        if item.index >= len(model_items):
            raise AppException(422, "Item index out of range")
        if item.index in decisions:
            raise AppException(422, "Duplicate item index")
        decisions[item.index] = item

    final_items: list[dict] = []
    carts: list[dict] = []  # cart-shaped item per final item, for grounding
    regrounds: list[int] = []  # positions in final_items to look up again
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
        cart = {**src, "dish_name": dish_name, "consumed_fraction": fraction}
        edited = dish_name != model_dish
        if decision is not None and decision.brand is not None and (decision.brand.strip() or None) != src.get("brand"):
            cart["brand"] = decision.brand.strip() or None
            edited = True
        old_grams = float(src.get("portion_grams_start") or 0)
        if decision is not None and decision.grams is not None and float(decision.grams) != old_grams:
            if old_grams > 0:
                cart["nutrition_full_portion"] = scale_block(src.get("nutrition_full_portion") or {}, decision.grams / old_grams)
            cart["portion_grams_start"] = float(decision.grams)
            edited = True
        if fraction_overridden or edited:
            adjusted = True
        if edited:
            regrounds.append(len(final_items))
        carts.append(cart)

        final_items.append({
            "source": SOURCE_MODEL,
            "index": index,
            "dish_name": dish_name,
            "brand": src.get("brand"),
            "consumed_fraction": fraction,
            "model_consumed_fraction": model_fraction,
            "nutrition_consumed": derive_consumed(cart.get("nutrition_full_portion") or {}, fraction),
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
        if added.grams or not added.calories:
            regrounds.append(len(final_items))
        carts.append({
            "dish_name": added.dish_name.strip(),
            "brand": (added.brand or "").strip() or None,
            "portion_grams_start": float(added.grams or 0),
            "consumed_fraction": float(added.consumed_fraction),
            "nutrition_full_portion": nutrition,
            "nutrition_source": SOURCE_MANUAL,
        })
        final_items.append({
            "source": SOURCE_USER,
            "index": None,
            "dish_name": added.dish_name.strip(),
            "brand": (added.brand or "").strip() or None,
            "consumed_fraction": float(added.consumed_fraction),
            "model_consumed_fraction": None,
            "nutrition_consumed": nutrition,
            "detection_method": DETECTION_MANUAL,
        })

    fallbacks = {i: (SOURCE_MANUAL if final_items[i]["source"] == SOURCE_USER else SOURCE_VLM) for i in regrounds}
    for source in set(fallbacks.values()):
        at = [i for i, s in fallbacks.items() if s == source]
        # an added item is a typed name: typed rules, and its macros are the wearer's, not an estimate
        typed = source == SOURCE_MANUAL
        grounded_items = ground_items([carts[i] for i in at], brand_hint, fallback_source=source,
                                      typed=typed, **({"density_ratio": None} if typed else {}))
        for i, grounded in zip(at, grounded_items):
            carts[i] = grounded
            if grounded["food_ref_id"]:
                final_items[i]["nutrition_consumed"] = grounded["nutrition_consumed"]
    for final, cart in zip(final_items, carts):
        final["brand"] = cart.get("brand")
        final["grams"] = float(cart.get("portion_grams_start") or 0) or None
        final["nutrition_source"] = cart.get("nutrition_source")
        final["food_ref_id"] = cart.get("food_ref_id")
    return final_items, removed, adjusted


def _meal_item_payload(final: dict, model_items: list[dict]) -> dict:
    """Map one final_items entry onto the dict meal_state._insert_meal_item
    expects."""
    if final["source"] == SOURCE_MODEL:
        return episode_item_payload({
            **model_items[final["index"]],
            "dish_name": final["dish_name"],
            "brand": final["brand"],
            "consumed_fraction": final["consumed_fraction"],
            "nutrition_consumed": final["nutrition_consumed"],
            "portion_grams_start": final["grams"] or 0,
            "nutrition_source": final["nutrition_source"],
            "food_ref_id": final["food_ref_id"],
        })
    grams = final.get("grams")
    return {
        "dish_name": final["dish_name"],
        "brand": final.get("brand"),
        "portion_eaten_percent": int(round(float(final["consumed_fraction"]) * 100)),
        **{field: int(final["nutrition_consumed"].get(field, 0)) for field in NUTRITION_FIELDS},
        "detection_method": final["detection_method"],
        "portion_size": DETECTION_MANUAL,
        "is_liquid": False,
        "confidence_percent": 100,
        "nutrition_source": final.get("nutrition_source"),
        "food_ref_id": final.get("food_ref_id"),
        "grams": round(grams * float(final["consumed_fraction"]), 1) if grams else None,
    }


def _upsert_confirmation(sb, row: dict) -> None:
    """One row per episode (unique on episode_id): a re-confirm or a later
    dismissal overwrites the wearer's previous answer."""
    sb.table(CONFIRMATIONS_TABLE).upsert(
        {"dismiss_reason": None, **row, "confirmed_at": _now().isoformat()},
        on_conflict="episode_id",
    ).execute()


CONFIRMABLE_STATES = (EpisodeState.ANALYZED, EpisodeState.CONFIRMED)


@router.post("/{episode_id}/confirm")
def confirm_episode(
    episode_id: uuid.UUID,
    body: EpisodeConfirmRequest,
    user: dict = Depends(get_current_user),
):
    """Review/edit: write the wearer's cart onto the episode's meal (replacing
    the auto-logged items, or creating the meal if auto-log didn't) and
    record the confirmation. Allowed again on a confirmed episode, so a meal
    can be edited later without duplicating it."""
    sb = get_supabase_client()
    eid = str(episode_id)
    episode = _load_owned_episode(sb, eid, user["id"])
    if episode.get("state") not in CONFIRMABLE_STATES:
        raise AppException(409, "Episode is not in a confirmable state")

    primary_id = episode.get("primary_analysis_id")
    analysis = _load_analyses_by_id(sb, [str(primary_id)]).get(str(primary_id)) if primary_id else None
    if analysis is None:
        # analyzed => primary_analysis_id set is an invariant of finalize;
        # a missing row means the analysis was deleted under us.
        raise AppException(409, "Episode has no primary analysis")
    model_items = _parsed_items(analysis)

    final_items, removed, adjusted = _build_final_items(body, model_items, episode.get("brand_hint"))
    if not final_items:
        # Nothing eaten is a dismissal, not a confirmation: a confirmed
        # episode with an empty cart would be truth "wearer ate, no items".
        raise AppException(422, "Nothing to confirm — dismiss instead")

    meal_id = log_episode_meal(episode, [_meal_item_payload(final, model_items) for final in final_items])
    if meal_id is None:
        raise AppException(409, "Episode is not in a confirmable state")

    res = (
        sb.table(EPISODES_TABLE)
        .update({"state": EpisodeState.CONFIRMED})
        .eq("id", eid)
        .in_("state", [str(s) for s in CONFIRMABLE_STATES])
        .execute()
    )
    if not (res.data if res is not None else None):
        # Dismissed while we wrote; the dismissal soft-deletes the meal.
        raise AppException(409, "Episode is not in a confirmable state")

    # Written last, once the episode is really confirmed, so a lost race can
    # never overwrite a dismissal's ground-truth row.
    _upsert_confirmation(sb, {
        "episode_id": eid,
        "user_id": user["id"],
        "analysis_id": str(primary_id),
        "final_items": final_items,
        "removed_item_indexes": removed,
        "adjusted": adjusted,
    })
    return {"status": "confirmed", "meal_id": meal_id, "kept": len(final_items)}


DISMISSABLE_STATES = (EpisodeState.ANALYZED, EpisodeState.CLOSED, EpisodeState.CONFIRMED)


@router.post("/{episode_id}/dismiss")
def dismiss_episode(
    episode_id: uuid.UUID,
    body: EpisodeDismissRequest,
    user: dict = Depends(get_current_user),
):
    """Not a meal: move the episode to dismissed, soft-delete the meal it
    auto-logged (or a confirmed one) and refresh that day's totals."""
    sb = get_supabase_client()
    eid = str(episode_id)
    episode = _load_owned_episode(sb, eid, user["id"])
    if episode.get("state") not in DISMISSABLE_STATES:
        raise AppException(409, "Episode is not in a dismissable state")

    primary_id = episode.get("primary_analysis_id")
    analysis = _load_analyses_by_id(sb, [str(primary_id)]).get(str(primary_id)) if primary_id else None
    model_items = _parsed_items(analysis)

    # A `closed` episode may become `analyzed` while the wearer is dismissing
    # it; either way the dismissal wins, finalize's conditional updates then
    # no-op, and a racing auto-log's link fails and soft-deletes its meal.
    res = (
        sb.table(EPISODES_TABLE)
        .update({"state": EpisodeState.DISMISSED})
        .eq("id", eid)
        .in_("state", [str(s) for s in DISMISSABLE_STATES])
        .execute()
    )
    rows = res.data if res is not None else None
    if not rows:
        raise AppException(409, "Episode is not in a dismissable state")

    meal_id = rows[0].get("meal_id") or episode.get("meal_id")
    if meal_id:
        soft_delete_meal(str(meal_id))
        refresh_daily_quietly(user["id"], episode["opened_at"])

    _upsert_confirmation(sb, {
        "episode_id": eid,
        "user_id": user["id"],
        "analysis_id": str(primary_id) if primary_id else None,
        "final_items": [],
        "removed_item_indexes": list(range(len(model_items))),
        "adjusted": True,
        "dismiss_reason": str(body.reason),
    })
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
