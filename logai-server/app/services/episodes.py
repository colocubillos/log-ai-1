"""Eating-episode state machine.

A necklace frame is never analyzed on its own. Frames that pass the cheap
food gate are attached to the wearer's single open episode; once no food has
been seen for EPISODE_IDLE_MINUTES the episode closes and is finalized as a
whole (sampling a handful of the sharpest frames for the VLM).

State machine: open -> closed -> analyzed -> confirmed | dismissed.

Concurrency model: several background workers may process frames for the
same user at once, so
  * the DB enforces one open episode per user (partial unique index) and an
    insert that loses the race (PostgREST 23505) re-fetches the winner;
  * every state transition is a conditional update `.eq("state", <prev>)`;
    an empty `.data` means another worker got there first and the caller
    treats it as a no-op (returns None).
All timestamps are written as ISO-8601 UTC strings.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from postgrest.exceptions import APIError

from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.models.enums import AnalysisProvider, EpisodeState, MealSource
from app.services.episode_analysis import (
    PROMPT_VERSION,
    EpisodeAnalysis,
    analyze_all,
    model_for,
)
from app.utils.storage import MEAL_PHOTOS_BUCKET

logger = logging.getLogger(__name__)

EPISODES_TABLE = "eating_episodes"
PHOTOS_TABLE = "photos"
ANALYSES_TABLE = "episode_analyses"

PG_UNIQUE_VIOLATION = "23505"
MAX_ANALYSIS_ATTEMPTS = 3
# Fraction of an episode's frames (the blurriest ones) dropped before sampling.
SHARPNESS_DROP_FRACTION = 0.30

ACTION_OPENED = "opened"
ACTION_ATTACHED = "attached"
ACTION_IGNORED = "ignored"


@dataclass(frozen=True)
class FrameOutcome:
    """What handle_frame did with one frame.

    action: "opened" | "attached" | "ignored"
    episode_id: the episode the frame now belongs to (None when ignored)
    closed_episode_id: an idle episode that this frame's arrival closed, if
        any — the caller is expected to finalize it.
    """
    action: str
    episode_id: str | None
    closed_episode_id: str | None = None


# --- time helpers -------------------------------------------------------------

def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _as_utc(value).isoformat()


def _parse_ts(value) -> datetime:
    """Parse a timestamptz as PostgREST returns it (ISO-8601, 'Z' or offset)."""
    if isinstance(value, datetime):
        return _as_utc(value)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return _as_utc(datetime.fromisoformat(text))


def _idle_window(idle_minutes: int | None) -> timedelta:
    minutes = settings.episode_idle_minutes if idle_minutes is None else idle_minutes
    return timedelta(minutes=minutes)


def _is_unique_violation(exc: APIError) -> bool:
    return str(getattr(exc, "code", "")) == PG_UNIQUE_VIOLATION


# --- reads ---------------------------------------------------------------------

def get_open_episode(user_id: str) -> dict | None:
    sb = get_supabase_client()
    res = (
        sb.table(EPISODES_TABLE)
        .select("*")
        .eq("user_id", user_id)
        .eq("state", EpisodeState.OPEN)
        .limit(1)
        .execute()
    )
    return res.data[0] if res.data else None


def get_episode(episode_id: str) -> dict | None:
    sb = get_supabase_client()
    res = sb.table(EPISODES_TABLE).select("*").eq("id", episode_id).limit(1).execute()
    return res.data[0] if res.data else None


def is_idle(episode: dict, now: datetime, idle_minutes: int | None = None) -> bool:
    """True once `now - last_food_at` reaches the idle window (inclusive)."""
    last_food_at = _parse_ts(episode["last_food_at"])
    return _as_utc(now) - last_food_at >= _idle_window(idle_minutes)


# --- transitions ---------------------------------------------------------------

def attach_frame(episode: dict, photo_id: str, taken_at: datetime) -> dict | None:
    """Add a food frame to an open episode: bump last_food_at/frame_count and
    point photos.episode_id at it. Returns None if the episode is no longer
    open (another worker closed it), in which case the photo is left alone."""
    sb = get_supabase_client()
    episode_id = episode["id"]
    # Frames may be processed out of order; last_food_at only moves forward.
    # (It also keeps the `last_food_at >= opened_at` check satisfied.)
    previous = _parse_ts(episode["last_food_at"])
    last_food_at = max(previous, _as_utc(taken_at))
    res = (
        sb.table(EPISODES_TABLE)
        .update({
            "last_food_at": _iso(last_food_at),
            "frame_count": int(episode.get("frame_count") or 0) + 1,
        })
        .eq("id", episode_id)
        .eq("state", EpisodeState.OPEN)
        .execute()
    )
    if not res.data:
        return None
    sb.table(PHOTOS_TABLE).update({"episode_id": episode_id}).eq("id", photo_id).execute()
    return res.data[0]


def open_episode(
    user_id: str,
    photo_id: str,
    taken_at: datetime,
    source: str = MealSource.NECKLACE,
    _retry: bool = True,
) -> dict:
    """Open a new episode seeded with `photo_id` as its first frame.

    If another worker opened one concurrently (unique violation on the
    one-open-per-user index) the winner is re-fetched and the frame is
    attached to it instead. If the winner has already closed again by then
    (double race) the whole open is retried once; a second failure raises
    RuntimeError so the caller marks the photo FAILED rather than silently
    dropping the frame."""
    sb = get_supabase_client()
    stamp = _iso(taken_at)
    try:
        res = (
            sb.table(EPISODES_TABLE)
            .insert({
                "user_id": user_id,
                "state": EpisodeState.OPEN,
                "source": source,
                "opened_at": stamp,
                "last_food_at": stamp,
                "frame_count": 1,
            })
            .execute()
        )
    except APIError as e:
        if not _is_unique_violation(e):
            raise
        logger.info("Photo %s: episode open lost the race; re-fetching", photo_id)
        existing = get_open_episode(user_id)
        if existing is not None:
            attached = attach_frame(existing, photo_id, taken_at)
            if attached is not None:
                return attached
        if _retry:
            return open_episode(user_id, photo_id, taken_at, source, _retry=False)
        raise RuntimeError("episode attach race")

    episode = res.data[0]
    sb.table(PHOTOS_TABLE).update({"episode_id": episode["id"]}).eq("id", photo_id).execute()
    return episode


def close_episode(episode_id: str, now: datetime) -> dict | None:
    """open -> closed. Recounts frame_count from photos so concurrent
    attach_frame increments that raced each other are corrected. Returns
    None when the episode was not open (someone else closed it)."""
    sb = get_supabase_client()
    res = (
        sb.table(EPISODES_TABLE)
        .update({"state": EpisodeState.CLOSED, "closed_at": _iso(now)})
        .eq("id", episode_id)
        .eq("state", EpisodeState.OPEN)
        .execute()
    )
    if not res.data:
        return None
    episode = dict(res.data[0])

    frames = sb.table(PHOTOS_TABLE).select("id").eq("episode_id", episode_id).execute()
    frame_count = len(frames.data or [])
    sb.table(EPISODES_TABLE).update({"frame_count": frame_count}).eq("id", episode_id).execute()
    episode["frame_count"] = frame_count
    return episode


def handle_frame(
    user_id: str,
    photo_id: str,
    taken_at: datetime,
    food_positive: bool,
    source: str = MealSource.NECKLACE,
) -> FrameOutcome:
    """Route one necklace frame through the state machine.

    * An open episode that has been idle for the window is closed first —
      whether or not this frame shows food — and reported back so the
      caller can finalize it.
    * A non-food frame is otherwise ignored.
    * A food frame attaches to the open episode, or opens a new one.
    """
    closed_episode_id: str | None = None
    episode = get_open_episode(user_id)

    if episode is not None and is_idle(episode, taken_at):
        if close_episode(episode["id"], taken_at) is not None:
            closed_episode_id = episode["id"]
        episode = None

    if not food_positive:
        return FrameOutcome(ACTION_IGNORED, None, closed_episode_id)

    if episode is not None:
        updated = attach_frame(episode, photo_id, taken_at)
        if updated is not None:
            return FrameOutcome(ACTION_ATTACHED, episode["id"], closed_episode_id)
        # The episode closed under us; fall through and start a fresh one.

    # ("opened" also covers the lost-race case where open_episode attached
    # the frame to a concurrently opened episode instead.)
    opened = open_episode(user_id, photo_id, taken_at, source)
    return FrameOutcome(ACTION_OPENED, opened["id"], closed_episode_id)


# --- sampling ------------------------------------------------------------------

def sample_indexes(n: int, k: int) -> list[int]:
    """Indexes of k frames spread evenly over n, always including the first
    and last. All indexes when n <= k."""
    if n <= 0 or k <= 0:
        return []
    if n <= k:
        return list(range(n))
    if k == 1:
        return [0]
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def _sharpness(row: dict) -> float:
    value = row.get("sharpness")
    try:
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _drop_blurriest(frames: list[dict], k: int) -> list[dict]:
    """Remove the bottom SHARPNESS_DROP_FRACTION of frames by sharpness,
    never the first or last food frame and never so many that fewer than k
    candidates remain. Chronological order is preserved."""
    n = len(frames)
    if n <= k or n < 3:
        return list(frames)
    drop = min(int(n * SHARPNESS_DROP_FRACTION), n - k, n - 2)
    if drop <= 0:
        return list(frames)
    interior = range(1, n - 1)
    blurriest = sorted(interior, key=lambda i: (_sharpness(frames[i]), i))[:drop]
    dropped = set(blurriest)
    return [frame for i, frame in enumerate(frames) if i not in dropped]


def select_sampled_photos(episode_id: str, k: int | None = None) -> list[str]:
    """Pick the photo ids the VLM will see: sharpness-filter, then spread
    k = EPISODE_MAX_FRAMES picks evenly across what remains."""
    k = settings.episode_max_frames if k is None else k
    sb = get_supabase_client()
    res = (
        sb.table(PHOTOS_TABLE)
        .select("id, sharpness, created_at")
        .eq("episode_id", episode_id)
        .order("created_at")
        .order("id")
        .execute()
    )
    frames = list(res.data or [])
    candidates = _drop_blurriest(frames, k)
    return [candidates[i]["id"] for i in sample_indexes(len(candidates), k)]


# --- finalization --------------------------------------------------------------

Frame = tuple[datetime, bytes]
AnalysisRunner = Callable[[list[Frame], list[str], int | None], dict[str, EpisodeAnalysis | Exception]]


def load_frames(sb, photos: list[dict]) -> list[Frame]:
    """Download each sampled photo from Storage. Returns (taken_at, bytes)
    pairs in chronological order regardless of the order `photos` came in."""
    ordered = sorted(photos, key=lambda row: (_parse_ts(row["created_at"]), str(row.get("id", ""))))
    bucket = sb.storage.from_(MEAL_PHOTOS_BUCKET)
    return [(_parse_ts(row["created_at"]), bucket.download(row["storage_path"])) for row in ordered]


def _sampled_photo_rows(sb, photo_ids: list[str]) -> list[dict]:
    if not photo_ids:
        return []
    res = (
        sb.table(PHOTOS_TABLE)
        .select("id, storage_path, created_at")
        .in_("id", list(photo_ids))
        .execute()
    )
    return list(res.data or [])


def _analysis_row(episode_id: str, provider: str, result: EpisodeAnalysis | Exception) -> dict:
    """One episode_analyses row per provider. Failures store the exception
    type only — never its message, which may echo request details."""
    if isinstance(result, EpisodeAnalysis):
        return {
            "episode_id": episode_id,
            "provider": provider,
            "model": result.model,
            "prompt_version": result.prompt_version,
            "raw_response": result.raw_response(),
            "parsed": result.parsed(),
            "latency_ms": result.latency_ms,
            "cost_usd": result.cost_usd,
        }
    return {
        "episode_id": episode_id,
        "provider": provider,
        "model": model_for(provider),
        "prompt_version": PROMPT_VERSION,
        "raw_response": {"text": "", "usage": {}},
        "error": type(result).__name__,
    }


def _configured_providers() -> list[str]:
    """ANALYSIS_PROVIDERS entries the DB check constraint accepts; a typo is
    logged and skipped rather than stalling every finalize."""
    known = set(AnalysisProvider)
    providers = settings.analysis_providers_list
    unknown = [p for p in providers if p not in known]
    if unknown:
        logger.warning("Ignoring unknown analysis provider(s) in ANALYSIS_PROVIDERS: %s", ", ".join(unknown))
    return [p for p in providers if p in known]


def _pick_primary(providers: list[str], results: dict) -> str | None:
    """The first configured provider's success, else the first success in
    configured order, else None."""
    for provider in providers:
        if isinstance(results.get(provider), EpisodeAnalysis):
            return provider
    return None


def finalize_episode(
    episode_id: str,
    run_analysis: AnalysisRunner | None = None,
) -> dict | None:
    """Take a closed episode forward: dismiss it when it has too few frames,
    otherwise persist the sampled frame ids, run every configured analysis
    provider over the sampled frames, store one episode_analyses row per
    provider and move closed -> analyzed with the primary provider's verdict.

    `run_analysis(frames, providers, total_frames)` defaults to the real
    `analyze_all`; tests inject a stub with the same shape. When every
    provider fails the episode stays `closed` (its error rows are still
    stored) and close_stale_episodes retries it, up to MAX_ANALYSIS_ATTEMPTS.

    Returns None when the episode is not in `closed` state, or when another
    worker has already claimed it.

    Claim: the episode is claimed by a conditional bump of analysis_attempts
    (n -> n+1, matched on state=closed and analysis_attempts=n). A
    handle_frame-triggered finalize and a close-stale retry racing on the
    same episode can therefore never both proceed past this point."""
    sb = get_supabase_client()
    episode = get_episode(episode_id)
    if episode is None or episode.get("state") != EpisodeState.CLOSED:
        return None

    attempts = int(episode.get("analysis_attempts") or 0)
    claim = (
        sb.table(EPISODES_TABLE)
        .update({"analysis_attempts": attempts + 1})
        .eq("id", episode_id)
        .eq("state", EpisodeState.CLOSED)
        .eq("analysis_attempts", attempts)
        .execute()
    )
    if not claim.data:
        logger.info("Episode %s: already claimed by another worker", episode_id)
        return None
    episode = claim.data[0]

    if int(episode.get("frame_count") or 0) < settings.episode_min_frames:
        res = (
            sb.table(EPISODES_TABLE)
            .update({"state": EpisodeState.DISMISSED})
            .eq("id", episode_id)
            .eq("state", EpisodeState.CLOSED)
            .execute()
        )
        if not res.data:
            return None
        logger.info("Episode %s dismissed: %s frame(s)", episode_id, episode.get("frame_count"))
        return res.data[0]

    sampled = select_sampled_photos(episode_id)
    res = (
        sb.table(EPISODES_TABLE)
        .update({"sampled_photo_ids": sampled})
        .eq("id", episode_id)
        .eq("state", EpisodeState.CLOSED)
        .execute()
    )
    if not res.data:
        return None
    episode = res.data[0]

    # The analysis_attempts claim above is the idempotency gate: exactly one
    # worker reaches this line per attempt, so nothing below bumps it again.
    frames = load_frames(sb, _sampled_photo_rows(sb, sampled))
    providers = _configured_providers()
    runner = analyze_all if run_analysis is None else run_analysis
    results = runner(frames, providers, int(episode.get("frame_count") or 0) or None)

    analysis_ids: dict[str, str] = {}
    for provider in providers:
        result = results.get(provider)
        if result is None:
            result = RuntimeError("provider produced no result")
        inserted = sb.table(ANALYSES_TABLE).insert(_analysis_row(episode_id, provider, result)).execute()
        if inserted.data:
            analysis_ids[provider] = inserted.data[0]["id"]

    primary = _pick_primary(providers, results)
    if primary is None:
        logger.warning(
            "Episode %s: every analysis provider failed (%s); staying closed for retry",
            episode_id,
            ", ".join(f"{p}={type(results.get(p)).__name__}" for p in providers),
        )
        return episode
    if primary != providers[0]:
        logger.info("Episode %s: primary provider %s failed, using %s", episode_id, providers[0], primary)

    primary_analysis_id = analysis_ids.get(primary)
    if not primary_analysis_id:
        # Invariant: analyzed => primary_analysis_id set. Without the row id
        # the episode stays closed and the cron retries the attempt.
        logger.warning("Episode %s: analysis row insert returned no id; staying closed", episode_id)
        return episode

    verdict: EpisodeAnalysis = results[primary]
    res = (
        sb.table(EPISODES_TABLE)
        .update({
            "state": EpisodeState.ANALYZED,
            "wearer_eating": verdict.wearer_eating,
            "wearer_confidence": verdict.wearer_confidence,
            "primary_analysis_id": primary_analysis_id,
        })
        .eq("id", episode_id)
        .eq("state", EpisodeState.CLOSED)
        .execute()
    )
    if not res.data:
        return None
    logger.info(
        "Episode %s analyzed via %s: wearer_eating=%s (%.2f), %d item(s)",
        episode_id, primary, verdict.wearer_eating, verdict.wearer_confidence, len(verdict.items),
    )
    return res.data[0]


def close_stale_episodes(now: datetime) -> dict[str, list[str]]:
    """Cron fallback: close every open episode idle past the window, and
    list closed episodes still eligible for an analysis retry.

    Returns {"closed": [ids closed by this call], "retry": [closed ids with
    analysis_attempts < MAX_ANALYSIS_ATTEMPTS, excluding the ones above]}."""
    sb = get_supabase_client()
    now = _as_utc(now)
    cutoff = _iso(now - _idle_window(None))

    stale = (
        sb.table(EPISODES_TABLE)
        .select("id, last_food_at")
        .eq("state", EpisodeState.OPEN)
        .lte("last_food_at", cutoff)
        .execute()
    )
    closed: list[str] = []
    for row in stale.data or []:
        if close_episode(row["id"], now) is not None:
            closed.append(row["id"])

    pending = (
        sb.table(EPISODES_TABLE)
        .select("id, analysis_attempts")
        .eq("state", EpisodeState.CLOSED)
        .lt("analysis_attempts", MAX_ANALYSIS_ATTEMPTS)
        .execute()
    )
    already = set(closed)
    retry = [
        row["id"]
        for row in pending.data or []
        if int(row.get("analysis_attempts") or 0) < MAX_ANALYSIS_ATTEMPTS and row["id"] not in already
    ]
    return {"closed": closed, "retry": retry}
