"""Ground items in food_reference: the VLM (or the wearer) names the food and
its grams, and the database supplies the numbers.

For each item: its brand (or the episode's brand_hint) is searched first
among that brand's rows; otherwise the generic top-k from match_food. The
best row at or above MATCH_THRESHOLD wins and its per-100 g values are
scaled by the item's grams. With no match (or no grams) the item keeps the
numbers it came with, tagged `fallback_source`.

A lookup failure (embeddings or RPC down) never fails the caller: every
item just falls back.
"""
from __future__ import annotations

import logging
import re

from app.services.episode_analysis import MAX_GRAMS, derive_consumed
from app.services.meal_state import NUTRITION_FIELDS, NUTRITION_MAX, _clamped_float

logger = logging.getLogger(__name__)

EMBED_MODEL = "text-embedding-3-small"
EMBED_DIMS = 512
TOP_K = 5
# Cosine similarity a match_food row needs to be trusted. Tuned with
# DENSITY_RATIO on the even half of 150 Nutrition5k test dishes
# (scripts.eval_nutrition5k --ground), S3: kcal MAPE 62.5% -> 57.5% there,
# 77.7% -> 77.2% on the held-out half. Top-20 + word-overlap re-rank: no gain.
MATCH_THRESHOLD = 0.75
# Typed names ("banana") are short and embed far from USDA's "Banana, raw"
# (0.58), and there is no model estimate to sanity-check against, so they
# take a lower cutoff but every typed word must be in the row's name.
# ponytail: not benchmarked (Nutrition5k has no typed names); the editor
# shows the matched name so a wrong pick is visible and renameable.
TYPED_THRESHOLD = 0.5
TYPED_TOP_K = 20
# A match whose kcal/100 g is off the model's own estimate by more than this
# factor is implausible ("pear" -> "Pear, dried"), so the next row is tried.
# Tuned with MATCH_THRESHOLD. None turns the check off.
DENSITY_RATIO: float | None = 3.0
DEFAULT_GRAMS = 100.0  # a named food with no grams and no portions in its row
# A row naming one of these when the query doesn't is a processed variant
# ("Banana, baked", "Pear, dried"); it is only used when nothing plainer passes.
PROCESSED_WORDS = {"dried", "dehydrated", "baked", "fried", "chip", "meatle", "frozen", "canned",
                   "powder", "candied", "imitation", "substitute", "babyfood", "dry", "mix"}

SOURCE_VLM = "vlm_estimate"
SOURCE_MANUAL = "manual"


def embed_texts(texts: list[str]) -> list[list[float]]:
    from openai import OpenAI

    from app.core.config import settings

    res = OpenAI(api_key=settings.openai_api_key).embeddings.create(
        model=EMBED_MODEL, input=texts, dimensions=EMBED_DIMS,
    )
    return [d.embedding for d in res.data]


def match_food(vector: list[float], brand: str | None = None, k: int = TOP_K) -> list[dict]:
    from app.core.supabase import get_supabase_client

    res = get_supabase_client().rpc("match_food", {"query_embedding": vector, "brand": brand, "k": k}).execute()
    return list(res.data or [])


def plausible(row: dict, item: dict, ratio: float | None) -> bool:
    """The row's kcal/100 g is within `ratio`x of the item's own estimate.
    Items with no estimate (typed name only) accept any row."""
    grams = _clamped_float(item.get("portion_grams_start"), 0.0, 0.0, MAX_GRAMS)
    kcal = _clamped_float((item.get("nutrition_full_portion") or {}).get("calories"), 0.0, 0.0, NUTRITION_MAX)
    if ratio is None or grams <= 0 or kcal <= 0:
        return True
    est = kcal / grams * 100
    ref = _clamped_float(row.get("calories"), 0.0, 0.0, 1e6)
    return est / ratio <= ref <= est * ratio


def words(text) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", str(text or "").lower()) if len(w) > 2}


def best_row(rows: list[dict], threshold: float, item: dict | None = None, ratio: float | None = None,
             typed: bool = False) -> dict | None:
    """The most similar plausible row at or above `threshold`; for a typed
    name, only rows whose name contains every typed word."""
    need = words((item or {}).get("dish_name")) if typed else set()
    ok = [r for r in rows if float(r.get("similarity") or 0) >= threshold and plausible(r, item or {}, ratio)
          and need <= words(r.get("name"))]
    extra = PROCESSED_WORDS - words((item or {}).get("dish_name"))
    plain = [r for r in ok if not (words(r.get("name")) & extra)]
    return max(plain or ok, key=lambda r: float(r.get("similarity") or 0), default=None)


def portion_grams(row: dict) -> float:
    """The row's listed portion nearest 100 g ("1 medium" = 118 g, not "1
    almond" = 1.2 g), else 100 g."""
    grams = [_clamped_float(p.get("grams"), 0.0, 0.0, MAX_GRAMS) for p in row.get("portions") or [] if isinstance(p, dict)]
    return min((g for g in grams if g > 0), key=lambda g: abs(g - DEFAULT_GRAMS), default=DEFAULT_GRAMS)


def scale(row: dict, grams: float) -> dict[str, int]:
    """Per-100 g reference values x grams, as the integer nutrition block."""
    return {
        f: max(0, min(NUTRITION_MAX, int(round(_clamped_float(row.get(f), 0.0, 0.0, 1e6) * grams / 100))))
        for f in NUTRITION_FIELDS
    }


def apply_row(item: dict, row: dict, grams: float) -> dict:
    full = scale(row, grams)
    return {
        **item,
        "portion_grams_start": grams,
        "nutrition_full_portion": full,
        "nutrition_consumed": derive_consumed(full, item.get("consumed_fraction", 1.0)),
        "nutrition_source": str(row.get("source") or SOURCE_VLM),
        "food_ref_id": str(row["id"]) if row.get("id") else None,
        "food_ref_name": str(row.get("name") or ""),
    }


def fallback(item: dict, source: str) -> dict:
    return {**item, "nutrition_source": source, "food_ref_id": None, "food_ref_name": None}


def find_row(vector, brand: str | None, matcher, threshold: float, item: dict | None = None,
             ratio: float | None = None, typed: bool = False) -> dict | None:
    """Brand rows first (a brand hit beats any generic one), then generic."""
    k = TYPED_TOP_K if typed else TOP_K
    if brand:
        row = best_row(matcher(vector, brand, k), threshold, item, ratio, typed)
        if row is not None:
            return row
    return best_row(matcher(vector, None, k), threshold, item, ratio, typed)


def ground_items(
    items: list[dict],
    brand_hint: str | None = None,
    *,
    fallback_source: str = SOURCE_VLM,
    embed=None,
    matcher=None,
    threshold: float | None = None,
    density_ratio: float | None = DENSITY_RATIO,
    typed: bool = False,
) -> list[dict]:
    """Items are analysis-cart dicts (dish_name, brand, portion_grams_start,
    consumed_fraction, nutrition_full_portion). Returns new dicts with
    nutrition_source / food_ref_id / food_ref_name set and, when grounded,
    nutrition_full_portion + nutrition_consumed recomputed from the row.
    `typed` = names the wearer typed (see TYPED_THRESHOLD)."""
    if threshold is None:
        threshold = TYPED_THRESHOLD if typed else MATCH_THRESHOLD
    if not items:
        return []
    embed = embed or embed_texts  # late-bound so tests can stub the network
    matcher = matcher or match_food
    try:
        vectors = embed([str(it.get("dish_name") or "") for it in items])
    except Exception as e:  # noqa: BLE001 — a lookup outage never blocks a meal
        logger.warning("Nutrition lookup: embedding failed (%s); keeping item numbers", type(e).__name__)
        return [fallback(it, fallback_source) for it in items]

    out = []
    for item, vector in zip(items, vectors):
        try:
            row = find_row(vector, item.get("brand") or brand_hint, matcher, threshold, item, density_ratio, typed)
        except Exception as e:  # noqa: BLE001
            logger.warning("Nutrition lookup: match_food failed (%s)", type(e).__name__)
            row = None
        grams = _clamped_float(item.get("portion_grams_start"), default=0.0, lo=0.0, hi=MAX_GRAMS)
        if row is not None and not grams and not any((item.get("nutrition_full_portion") or {}).values()):
            grams = portion_grams(row)  # typed "banana", nothing else: one standard portion
        out.append(apply_row(item, row, grams) if row is not None and grams else fallback(item, fallback_source))
    return out


def scale_block(block: dict, ratio: float) -> dict[str, int]:
    """A nutrition block x ratio (a grams edit on an item with no match)."""
    return {f: max(0, min(NUTRITION_MAX, int(round(float(block.get(f) or 0) * ratio)))) for f in NUTRITION_FIELDS}


def ground_typed(items: list[dict]) -> list[dict]:
    """Typed meal items (the numbers are what was eaten; `grams` optional).
    An item with grams, or with no calories, is looked up and, on a match,
    takes the reference numbers; the rest keep what was typed. Every item
    comes back with nutrition_source / food_ref_id / grams set."""
    out = [{**it, "nutrition_source": SOURCE_MANUAL, "food_ref_id": None} for it in items]
    want = [i for i, it in enumerate(items) if it.get("grams") or not it.get("calories")]
    cart = [{
        "dish_name": items[i].get("dish_name"),
        "brand": items[i].get("brand"),
        "portion_grams_start": items[i].get("grams") or 0,
        "consumed_fraction": 1.0,
        "nutrition_full_portion": {f: items[i].get(f) or 0 for f in NUTRITION_FIELDS},
    } for i in want]
    for i, g in zip(want, ground_items(cart, fallback_source=SOURCE_MANUAL, typed=True, density_ratio=None)):
        if g["food_ref_id"]:
            out[i].update(g["nutrition_full_portion"], grams=g["portion_grams_start"],
                          nutrition_source=g["nutrition_source"], food_ref_id=g["food_ref_id"])
    return out
