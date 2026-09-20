"""Episode scorecard: score model predictions against the wearer's confirmed carts.

Ground truth is every `episode_confirmations` row whose episode is
`confirmed` or `dismissed`:

  * confirmed with >= 1 `final_items` entry  -> wearer was eating (True)
  * dismissed with reason `not_eating`       -> wearer was not eating (False)
  * dismissed for any other reason           -> wearer metric undefined
    (the episode is still listed and its items scored)

Predictions come from one of three sources, chosen on the command line:

  rerun (default)   download the episode's sampled frames from Storage and
                    call analyze_episode(...) for --provider. Spends money.
                    --persist also stores each result as an episode_analyses
                    row so the run is logged like a production analysis.
  --from-logged     the most recent episode_analyses row for (episode,
                    provider, prompt_version) with a non-null `parsed`.
                    Zero model calls; how the Gemini shadow gets scored.
  --baseline legacy today's per-photo path replayed over the same frames:
                    analyze_food(frame, skip_food_check=True) per sampled
                    frame, then the old meal_state dedup rule in memory.

Scoring is identical for every source (see score_episode). All scoring
helpers are pure and importable; tests/test_eval_scoring.py covers them.

Caveat: the primary provider's logged predictions are what the wearer saw
in the cart and edited from, so scoring them --from-logged is anchored and
flatters that provider. Rerun, the shadow provider and the legacy baseline
are the fair comparison.

Usage (from logai-server/):
    .venv/bin/python -m scripts.eval_episodes --from-logged --provider gemini
    .venv/bin/python -m scripts.eval_episodes --provider openai --limit 10 --out out.json
    .venv/bin/python -m scripts.eval_episodes --baseline legacy --limit 10

This script never prints raw model text or storage paths.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any

from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.models.enums import AnalysisProvider, DismissReason, EpisodeState
from app.services.analysis import analyze_food
from app.services.episode_analysis import PROMPT_VERSION, EpisodeAnalysis, analyze_episode, model_for
from app.services.episodes import (
    ANALYSES_TABLE,
    EPISODES_TABLE,
    _analysis_row,
    _parse_ts,
    _sampled_photo_rows,
    load_frames,
)
from app.services.meal_state import (
    DUPLICATE_WINDOW_MINUTES,
    NUTRITION_FIELDS,
    PORTION_INCREASE_THRESHOLD,
    _sanitize_analysis,
)

logger = logging.getLogger(__name__)

CONFIRMATIONS_TABLE = "episode_confirmations"

SOURCE_USER = "user"
MATCH_THRESHOLD = 0.6

MODE_RERUN = "rerun"
MODE_LOGGED = "logged"
MODE_LEGACY = "legacy"
# analyze_food hard-codes its model; the label keeps legacy reports comparable.
LEGACY_MODEL = "gpt-4o"
LEGACY_PROMPT_VERSION = "legacy-single-frame"

TRUTH_STATES = {EpisodeState.CONFIRMED, EpisodeState.DISMISSED}

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")


# --- scoring (pure) ---------------------------------------------------------------

def normalize_name(name: Any, brand: Any = None) -> str:
    """Lowercase, drop punctuation, collapse whitespace, and strip a leading
    brand prefix ("Coca-Cola Zero" with brand "Coca-Cola" -> "zero") so the
    same product named with and without its brand still matches. A name that
    IS the brand is left alone rather than emptied."""
    text = _WS_RE.sub(" ", _PUNCT_RE.sub(" ", str(name or "").lower().replace("_", " "))).strip()
    if not brand:
        return text
    brand_text = _WS_RE.sub(" ", _PUNCT_RE.sub(" ", str(brand).lower().replace("_", " "))).strip()
    if brand_text and text != brand_text and text.startswith(brand_text + " "):
        return text[len(brand_text) + 1:].strip()
    return text


def name_similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def match_items(pred: list[dict], truth: list[dict], threshold: float = MATCH_THRESHOLD) -> list[dict]:
    """Greedy best-first one-to-one matching on normalized dish names.

    Every (pred, truth) pair is scored with difflib's ratio; pairs are taken
    from the highest score down, skipping any pair whose pred or truth item
    is already matched, and stopping below `threshold`. Returns
    [{"pred_index", "truth_index", "score"}] sorted by pred_index."""
    pred_names = [normalize_name(p.get("dish_name"), p.get("brand")) for p in pred]
    truth_names = [normalize_name(t.get("dish_name"), t.get("brand")) for t in truth]
    candidates = [
        (name_similarity(pn, tn), i, j)
        for i, pn in enumerate(pred_names)
        for j, tn in enumerate(truth_names)
    ]
    # Highest score first; ties break on the earliest pred, then truth, index.
    candidates.sort(key=lambda c: (-c[0], c[1], c[2]))

    used_pred: set[int] = set()
    used_truth: set[int] = set()
    matches: list[dict] = []
    for score, i, j in candidates:
        if score < threshold:
            break
        if i in used_pred or j in used_truth:
            continue
        used_pred.add(i)
        used_truth.add(j)
        matches.append({"pred_index": i, "truth_index": j, "score": round(score, 4)})
    matches.sort(key=lambda m: m["pred_index"])
    return matches


def _fraction(item: dict) -> float:
    try:
        return float(item.get("consumed_fraction") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _calories(item: dict) -> float:
    nutrition = item.get("nutrition_consumed") or {}
    try:
        return float(nutrition.get("calories") or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def _mean(values: list[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def truth_from_confirmation(episode: dict, confirmation: dict) -> dict:
    """Ground truth for one episode.

    wearer_eating: True (confirmed, >= 1 final item), False (dismissed as
    not_eating), None otherwise (excluded from the wearer metric).
    items: the confirmed final_items (empty for a dismissal)."""
    state = str(episode.get("state") or "")
    items = list(confirmation.get("final_items") or [])
    reason = confirmation.get("dismiss_reason")

    wearer: bool | None = None
    if state == EpisodeState.CONFIRMED and items:
        wearer = True
    elif state == EpisodeState.DISMISSED and reason == DismissReason.NOT_EATING:
        wearer = False

    return {
        "wearer_eating": wearer,
        "state": state,
        "dismiss_reason": reason,
        "items": items,
    }


def score_episode(truth: dict, pred: dict, threshold: float = MATCH_THRESHOLD) -> dict:
    """Per-episode metrics for one (truth, prediction) pair.

    * wearer_correct: pred wearer_eating == truth wearer_eating; None when
      either side is undefined.
    * precision = matched / len(pred items); recall = matched / len(truth
      items). Both are 1.0 when both lists are empty. A 0/0 with the other
      list non-empty is None (excluded from the mean) so an empty prediction
      against a real cart is scored by recall = 0, not by a fake precision.
    * User-added truth items (source == "user") are never matched: the
      model did not predict them, so they count as recall misses.
    * fraction_abs_errors / calorie_abs_errors: |pred - truth| over matched
      pairs, on consumed_fraction and consumed calories."""
    truth_items = list(truth.get("items") or [])
    pred_items = list(pred.get("items") or [])

    model_truth = [(j, t) for j, t in enumerate(truth_items) if t.get("source") != SOURCE_USER]
    raw_matches = match_items(pred_items, [t for _, t in model_truth], threshold)
    matches = [
        {"pred_index": m["pred_index"], "truth_index": model_truth[m["truth_index"]][0], "score": m["score"]}
        for m in raw_matches
    ]

    matched = len(matches)
    n_pred, n_truth = len(pred_items), len(truth_items)
    if n_pred == 0 and n_truth == 0:
        precision: float | None = 1.0
        recall: float | None = 1.0
    else:
        precision = (matched / n_pred) if n_pred else None
        recall = (matched / n_truth) if n_truth else None

    fraction_errors = [
        abs(_fraction(pred_items[m["pred_index"]]) - _fraction(truth_items[m["truth_index"]]))
        for m in matches
    ]
    calorie_errors = [
        abs(_calories(pred_items[m["pred_index"]]) - _calories(truth_items[m["truth_index"]]))
        for m in matches
    ]

    truth_wearer = truth.get("wearer_eating")
    pred_wearer = pred.get("wearer_eating")
    wearer_correct = None
    if truth_wearer is not None and pred_wearer is not None:
        wearer_correct = bool(pred_wearer) == bool(truth_wearer)

    return {
        "wearer_correct": wearer_correct,
        "precision": precision,
        "recall": recall,
        "n_pred": n_pred,
        "n_truth": n_truth,
        "n_truth_user_added": sum(1 for t in truth_items if t.get("source") == SOURCE_USER),
        "n_matched": matched,
        "matches": matches,
        "fraction_abs_errors": fraction_errors,
        "calorie_abs_errors": calorie_errors,
        "mae_fraction": _mean(fraction_errors),
        "mae_calories": _mean(calorie_errors),
    }


def aggregate(episode_scores: list[dict], costs: list[float] | None = None) -> dict:
    """Roll per-episode scores up. Precision/recall are means over episodes
    where they are defined; F1 is computed from those means; MAEs pool
    every matched pair across episodes (so an episode with more items
    weighs more, which is what a per-item error should do)."""
    wearer = [s["wearer_correct"] for s in episode_scores if s.get("wearer_correct") is not None]
    precisions = [s["precision"] for s in episode_scores if s.get("precision") is not None]
    recalls = [s["recall"] for s in episode_scores if s.get("recall") is not None]
    fraction_errors = [e for s in episode_scores for e in s.get("fraction_abs_errors", [])]
    calorie_errors = [e for s in episode_scores for e in s.get("calorie_abs_errors", [])]

    mean_p = _mean(precisions)
    mean_r = _mean(recalls)
    f1 = None
    if mean_p is not None and mean_r is not None and (mean_p + mean_r) > 0:
        f1 = 2 * mean_p * mean_r / (mean_p + mean_r)

    cost_values = [c for c in (costs or []) if c is not None]
    return {
        "n_episodes": len(episode_scores),
        "n_wearer_scored": len(wearer),
        "wearer_accuracy": (sum(1 for w in wearer if w) / len(wearer)) if wearer else None,
        "mean_precision": mean_p,
        "mean_recall": mean_r,
        "f1": f1,
        "mae_fraction": _mean(fraction_errors),
        "mae_calories": _mean(calorie_errors),
        "n_matched_pairs": len(fraction_errors),
        "n_truth_items": sum(int(s.get("n_truth", 0)) for s in episode_scores),
        "n_pred_items": sum(int(s.get("n_pred", 0)) for s in episode_scores),
        "total_cost_usd": round(sum(cost_values), 6) if cost_values else None,
    }


# --- prediction shaping (pure) --------------------------------------------------

def items_from_parsed(parsed: dict | None) -> list[dict]:
    """The scoring-relevant slice of episode_analyses.parsed items (or of an
    EpisodeAnalysis.parsed()). Evidence text is deliberately dropped."""
    if not isinstance(parsed, dict):
        return []
    items = parsed.get("items")
    if not isinstance(items, list):
        return []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        out.append({
            "dish_name": str(item.get("dish_name") or "unknown"),
            "brand": item.get("brand"),
            "consumed_fraction": _fraction(item),
            "nutrition_consumed": dict(item.get("nutrition_consumed") or {}),
        })
    return out


def _legacy_item(detection: dict) -> dict:
    portion = int(detection.get("portion_eaten_percent", 100))
    return {
        "dish_name": detection["dish_name"],
        "brand": detection.get("brand"),
        "portion_eaten_percent": portion,
        "consumed_fraction": portion / 100.0,
        "nutrition_consumed": {field: int(detection.get(field, 0) or 0) for field in NUTRITION_FIELDS},
    }


def replay_legacy(detections: list[tuple[datetime, dict | None]]) -> list[dict]:
    """Replay meal_state.find_or_create_meal's dedup rule in memory over
    per-frame detections ((taken_at, analysis-or-None) pairs).

    A detection joins the most recent "meal" opened within
    DUPLICATE_WINDOW_MINUTES of the frame's timestamp, else opens a new one.
    Within a meal, a dish already present (case-insensitive) is a duplicate
    unless its portion grew by >= PORTION_INCREASE_THRESHOLD points, in which
    case the portion and macros are replaced; a different dish is added.
    Returns every item across every meal as scorable prediction items.

    Frame timestamps stand in for the wall-clock `now()` the live path uses."""
    window = timedelta(minutes=DUPLICATE_WINDOW_MINUTES)
    meals: list[dict] = []  # {"started_at": datetime, "items": [item]}

    ordered = sorted(
        ((ts if isinstance(ts, datetime) else _parse_ts(ts)), det) for ts, det in detections
    )
    for taken_at, detection in ordered:
        if not detection:
            continue
        analysis = _sanitize_analysis(detection)
        dish_key = analysis["dish_name"].lower()

        active = next((m for m in reversed(meals) if m["started_at"] >= taken_at - window), None)
        if active is None:
            meals.append({"started_at": taken_at, "items": [_legacy_item(analysis)]})
            continue

        existing = next((it for it in active["items"] if it["dish_name"].lower() == dish_key), None)
        if existing is None:
            active["items"].append(_legacy_item(analysis))
            continue
        new_portion = analysis["portion_eaten_percent"]
        if new_portion - existing["portion_eaten_percent"] >= PORTION_INCREASE_THRESHOLD:
            existing.update(_legacy_item(analysis))
        # else: duplicate — ignored, exactly like the live path.

    return [
        {
            "dish_name": it["dish_name"],
            "brand": it.get("brand"),
            "consumed_fraction": it["consumed_fraction"],
            "nutrition_consumed": it["nutrition_consumed"],
        }
        for meal in meals
        for it in meal["items"]
    ]


# --- data access ------------------------------------------------------------------

def _chunks(values: list, size: int = 100):
    for i in range(0, len(values), size):
        yield values[i:i + size]


def fetch_truth_rows(
    sb,
    *,
    limit: int | None,
    since: str | None,
    user_id: str | None,
    episode_ids: list[str] | None,
) -> list[tuple[dict, dict]]:
    """(episode, confirmation) pairs for confirmed/dismissed episodes,
    newest confirmation first."""
    query = (
        sb.table(CONFIRMATIONS_TABLE)
        .select("episode_id, user_id, analysis_id, final_items, removed_item_indexes, adjusted, dismiss_reason, confirmed_at")
        .order("confirmed_at", desc=True)
    )
    if since:
        query = query.gte("confirmed_at", since)
    if user_id:
        query = query.eq("user_id", user_id)
    if episode_ids:
        query = query.in_("episode_id", episode_ids)
    if limit:
        query = query.limit(limit)
    confirmations = list(query.execute().data or [])
    if not confirmations:
        return []

    episodes: dict[str, dict] = {}
    for chunk in _chunks([c["episode_id"] for c in confirmations]):
        res = (
            sb.table(EPISODES_TABLE)
            .select("id, user_id, state, opened_at, closed_at, frame_count, sampled_photo_ids, primary_analysis_id")
            .in_("id", chunk)
            .execute()
        )
        for row in res.data or []:
            episodes[row["id"]] = row

    pairs = []
    for confirmation in confirmations:
        episode = episodes.get(confirmation["episode_id"])
        if episode is None or episode.get("state") not in TRUTH_STATES:
            continue
        pairs.append((episode, confirmation))
    return pairs


def fetch_logged_analyses(sb, episode_ids: list[str], provider: str, prompt_version: str) -> dict[str, dict]:
    """Most recent parsed analysis per episode for (provider, prompt_version)."""
    latest: dict[str, dict] = {}
    for chunk in _chunks(episode_ids):
        res = (
            sb.table(ANALYSES_TABLE)
            .select("id, episode_id, provider, prompt_version, parsed, cost_usd, created_at")
            .in_("episode_id", chunk)
            .eq("provider", provider)
            .eq("prompt_version", prompt_version)
            .order("created_at", desc=True)
            .execute()
        )
        for row in res.data or []:
            if row.get("parsed") is None:
                continue
            if row["episode_id"] not in latest:
                latest[row["episode_id"]] = row
    return latest


# --- prediction sources -------------------------------------------------------------

def _pred(mode: str, wearer: bool | None, items: list[dict], **extra) -> dict:
    pred = {"mode": mode, "wearer_eating": wearer, "items": items, "error": None, "cost_usd": None}
    pred.update(extra)
    return pred


def _pred_error(mode: str, error: str) -> dict:
    return _pred(mode, None, [], error=error, skipped=True)


def predict_logged(episode: dict, logged: dict | None) -> dict:
    if logged is None:
        return _pred_error(MODE_LOGGED, "no_logged_analysis")
    parsed = logged.get("parsed") or {}
    wearer = parsed.get("wearer_eating")
    return _pred(
        MODE_LOGGED,
        bool(wearer) if wearer is not None else None,
        items_from_parsed(parsed),
        analysis_id=logged.get("id"),
        cost_usd=logged.get("cost_usd"),
    )


def _episode_frames(sb, episode: dict):
    photo_ids = list(episode.get("sampled_photo_ids") or [])
    if not photo_ids:
        return []
    return load_frames(sb, _sampled_photo_rows(sb, photo_ids))


def predict_rerun(sb, episode: dict, provider: str, persist: bool) -> dict:
    frames = _episode_frames(sb, episode)
    if not frames:
        return _pred_error(MODE_RERUN, "no_sampled_frames")
    try:
        result: EpisodeAnalysis = analyze_episode(frames, provider, total_frames=int(episode.get("frame_count") or 0) or None)
    except Exception as e:  # noqa: BLE001 — recorded per episode, never the message
        logger.warning("Episode %s: rerun via %s failed: %s", episode["id"][:8], provider, type(e).__name__)
        return _pred_error(MODE_RERUN, type(e).__name__)

    analysis_id = None
    if persist:
        inserted = sb.table(ANALYSES_TABLE).insert(_analysis_row(episode["id"], provider, result)).execute()
        if inserted.data:
            analysis_id = inserted.data[0].get("id")

    return _pred(
        MODE_RERUN,
        result.wearer_eating,
        items_from_parsed(result.parsed()),
        analysis_id=analysis_id,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms,
    )


def predict_legacy(sb, episode: dict) -> dict:
    frames = _episode_frames(sb, episode)
    if not frames:
        return _pred_error(MODE_LEGACY, "no_sampled_frames")
    detections: list[tuple[datetime, dict | None]] = []
    failures = 0
    for taken_at, image_bytes in frames:
        try:
            detections.append((taken_at, analyze_food(image_bytes, skip_food_check=True)))
        except Exception as e:  # noqa: BLE001 — one bad frame should not sink the episode
            failures += 1
            logger.warning("Episode %s: legacy frame analysis failed: %s", episode["id"][:8], type(e).__name__)
            detections.append((taken_at, None))
    if failures == len(frames):
        return _pred_error(MODE_LEGACY, "all_frames_failed")
    items = replay_legacy(detections)
    return _pred(MODE_LEGACY, len(items) > 0, items, frames_failed=failures)


# --- run ---------------------------------------------------------------------------

def _mode(args) -> str:
    if args.baseline == "legacy":
        return MODE_LEGACY
    if args.from_logged:
        return MODE_LOGGED
    return MODE_RERUN


def _truth_view(truth: dict) -> dict:
    return {
        "wearer_eating": truth["wearer_eating"],
        "state": truth["state"],
        "dismiss_reason": truth["dismiss_reason"],
        "items": [
            {
                "dish_name": t.get("dish_name"),
                "brand": t.get("brand"),
                "source": t.get("source"),
                "consumed_fraction": _fraction(t),
                "calories": _calories(t),
            }
            for t in truth["items"]
        ],
    }


def _pred_view(pred: dict) -> dict:
    view = {k: v for k, v in pred.items() if k != "items"}
    view["items"] = [
        {
            "dish_name": p.get("dish_name"),
            "brand": p.get("brand"),
            "consumed_fraction": _fraction(p),
            "calories": _calories(p),
        }
        for p in pred.get("items", [])
    ]
    return view


def run(sb, args) -> dict:
    mode = _mode(args)
    provider = args.provider
    prompt_version = args.prompt_version
    episode_ids = [e.strip() for e in args.episode_ids.split(",") if e.strip()] if args.episode_ids else None

    pairs = fetch_truth_rows(sb, limit=args.limit, since=args.since, user_id=args.user_id, episode_ids=episode_ids)
    logged = {}
    if mode == MODE_LOGGED and pairs:
        logged = fetch_logged_analyses(sb, [ep["id"] for ep, _ in pairs], provider, prompt_version)

    episodes_out = []
    scores = []
    costs = []
    skipped = 0
    for episode, confirmation in pairs:
        truth = truth_from_confirmation(episode, confirmation)
        if mode == MODE_LOGGED:
            pred = predict_logged(episode, logged.get(episode["id"]))
        elif mode == MODE_LEGACY:
            pred = predict_legacy(sb, episode)
        else:
            pred = predict_rerun(sb, episode, provider, args.persist)

        metrics = None
        if pred.get("skipped"):
            skipped += 1
        else:
            metrics = score_episode(truth, pred)
            scores.append(metrics)
            if mode == MODE_RERUN:
                costs.append(pred.get("cost_usd"))

        episodes_out.append({
            "episode_id": episode["id"],
            "opened_at": episode.get("opened_at"),
            "truth": _truth_view(truth),
            "pred": _pred_view(pred),
            "matches": (metrics or {}).get("matches", []),
            "metrics": {k: v for k, v in metrics.items() if k != "matches"} if metrics else None,
        })

    agg = aggregate(scores, costs if mode == MODE_RERUN else None)
    agg["n_skipped"] = skipped

    primary = (settings.analysis_providers_list or [AnalysisProvider.OPENAI])[0]
    return {
        "config": {
            "mode": mode,
            "provider": provider if mode != MODE_LEGACY else "openai",
            "model": LEGACY_MODEL if mode == MODE_LEGACY else model_for(provider),
            "prompt_version": prompt_version if mode != MODE_LEGACY else LEGACY_PROMPT_VERSION,
            "match_threshold": MATCH_THRESHOLD,
            "limit": args.limit,
            "since": args.since,
            "user_id": args.user_id,
            "episode_ids": episode_ids,
            "persist": bool(args.persist),
            "anchored": mode == MODE_LOGGED and provider == primary,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "aggregate": agg,
        "episodes": episodes_out,
    }


# --- output ------------------------------------------------------------------------

def _fmt_bool(value) -> str:
    if value is None:
        return "-"
    return "Y" if value else "N"


def _fmt_num(value, digits: int = 2, width: int = 6) -> str:
    if value is None:
        return "-".rjust(width)
    return f"{value:.{digits}f}".rjust(width)


def _pct(value) -> str:
    return "-" if value is None else f"{100 * value:.0f}%"


def render_table(report: dict) -> str:
    cfg = report["config"]
    agg = report["aggregate"]
    lines = []
    header = f"Episode scorecard — mode={cfg['mode']} provider={cfg['provider']} prompt={cfg['prompt_version']}"
    lines.append(header)
    if cfg.get("anchored"):
        lines.append(
            "NOTE: these are the primary provider's logged predictions — the wearer edited the cart from "
            "them, so truth is anchored to this output and the numbers flatter it. Compare with rerun, "
            "the shadow provider or --baseline legacy."
        )
    lines.append("")
    cols = f"{'episode':<8} {'date':<10} {'truth':<5} {'pred':<4} {'P':>6} {'R':>6} {'MAEfr':>6} {'MAEkc':>7} {'np/nt':>6}"
    lines.append(cols)
    lines.append("-" * len(cols))
    for ep in report["episodes"]:
        m = ep["metrics"]
        date = str(ep.get("opened_at") or "")[:10]
        truth_eating = _fmt_bool(ep["truth"]["wearer_eating"])
        if m is None:
            lines.append(
                f"{ep['episode_id'][:8]:<8} {date:<10} {truth_eating:<5} {'-':<4} "
                f"{'skipped':>28}  ({ep['pred'].get('error')})"
            )
            continue
        lines.append(
            f"{ep['episode_id'][:8]:<8} {date:<10} {truth_eating:<5} {_fmt_bool(ep['pred']['wearer_eating']):<4} "
            f"{_fmt_num(m['precision'])} {_fmt_num(m['recall'])} {_fmt_num(m['mae_fraction'])} "
            f"{_fmt_num(m['mae_calories'], 0, 7)} {str(m['n_pred']) + '/' + str(m['n_truth']):>6}"
        )
    lines.append("-" * len(cols))
    lines.append(
        f"{'ALL':<8} {'n=' + str(agg['n_episodes']):<10} "
        f"{'acc ' + _pct(agg['wearer_accuracy']):<10} "
        f"{_fmt_num(agg['mean_precision'])} {_fmt_num(agg['mean_recall'])} {_fmt_num(agg['mae_fraction'])} "
        f"{_fmt_num(agg['mae_calories'], 0, 7)} {str(agg['n_pred_items']) + '/' + str(agg['n_truth_items']):>6}"
    )
    lines.append("")
    lines.append(
        f"wearer accuracy {_pct(agg['wearer_accuracy'])} over {agg['n_wearer_scored']} scored | "
        f"P {_fmt_num(agg['mean_precision']).strip()} R {_fmt_num(agg['mean_recall']).strip()} "
        f"F1 {_fmt_num(agg['f1']).strip()} | MAE fraction {_fmt_num(agg['mae_fraction']).strip()} "
        f"MAE kcal {_fmt_num(agg['mae_calories'], 0).strip()} over {agg['n_matched_pairs']} matched pairs | "
        f"skipped {agg['n_skipped']}"
    )
    if agg.get("total_cost_usd") is not None:
        lines.append(f"rerun cost: ${agg['total_cost_usd']:.4f}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.eval_episodes",
        description="Score episode predictions against confirmed carts.",
    )
    parser.add_argument("--provider", choices=[p.value for p in AnalysisProvider], default=AnalysisProvider.OPENAI.value)
    parser.add_argument("--prompt-version", default=PROMPT_VERSION)
    parser.add_argument("--from-logged", action="store_true", help="score stored episode_analyses rows; no model calls")
    parser.add_argument("--baseline", choices=["legacy"], help="replay the old per-photo path over the same frames")
    parser.add_argument("--limit", type=int, default=None, help="newest N confirmations")
    parser.add_argument("--since", default=None, help="ISO timestamp; confirmations at or after it")
    parser.add_argument("--user-id", default=None)
    parser.add_argument("--episode-ids", default=None, help="comma-separated episode UUIDs")
    parser.add_argument("--out", default=None, help="write the full JSON report here")
    parser.add_argument("--persist", action="store_true", help="rerun mode only: store each result as an episode_analyses row")
    return parser


def validate_args(args) -> None:
    if args.from_logged and args.baseline:
        raise SystemExit("--from-logged and --baseline are mutually exclusive")
    if args.persist and (args.from_logged or args.baseline):
        raise SystemExit("--persist only applies to rerun mode")
    if args.since:
        try:
            _parse_ts(args.since)
        except ValueError:
            raise SystemExit("--since must be an ISO-8601 timestamp") from None


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    args = build_parser().parse_args(argv)
    validate_args(args)

    report = run(get_supabase_client(), args)
    print(render_table(report))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=str)
        print(f"\nJSON written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
