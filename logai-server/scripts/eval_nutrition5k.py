"""Nutrition5k VLM-only baseline: score the episode prompt on single overhead photos.

Ground truth is the public Nutrition5k dataset (Google, CVPR 2021): cafeteria
dishes weighed ingredient by ingredient, with per-dish totals. We take the
test split, keep the dishes that have a RealSense overhead RGB image and a
metadata row, and run analyze_all([one frame], [provider]) on each.

Nutrition5k weighs the whole plate, so predictions are the sum of every
item's `nutrition_full_portion` (NOT nutrition_consumed).

Grams: ep-v1.1 has no grams field, so grams come from an item's `grams` key
when present (a later prompt), else from an explicit "<n> g" in
`portion_size_start`, else unknown. Total-grams error is reported only over
dishes where every item has grams; per-ingredient grams error pairs predicted
items with Nutrition5k ingredients by name (see match_ingredients).

Data is fetched over HTTPS from gs://nutrition5k_dataset (only the split
list, the two metadata CSVs and the needed rgb.png files, never the 180 GB
bundle) and cached under logai-server/.cache/nutrition5k/.

Usage (from logai-server/):
    .venv/bin/python -m scripts.eval_nutrition5k --limit 3
    .venv/bin/python -m scripts.eval_nutrition5k --limit 150 --out results.json

Spends model money (one high-detail single-image call per dish). This script
never prints raw model text.
"""
from __future__ import annotations

import argparse
import csv
import http.client
import io
import json
import re
import statistics
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from scripts.eval_episodes import name_similarity, normalize_name

BASE_URL = "https://storage.googleapis.com/nutrition5k_dataset/nutrition5k_dataset/"
SPLIT_PATH = "dish_ids/splits/rgb_test_ids.txt"
METADATA_PATHS = ("metadata/dish_metadata_cafe1.csv", "metadata/dish_metadata_cafe2.csv")
IMAGE_PATH = "imagery/realsense_overhead/{dish_id}/rgb.png"
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "nutrition5k"

MACROS = ("calories", "protein_g", "carbs_g", "fat_g")
INGREDIENT_MATCH_THRESHOLD = 0.6
_GRAMS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:g|grams?)\b", re.IGNORECASE)


# --- pure helpers -----------------------------------------------------------------

def parse_metadata_row(row: list[str]) -> dict:
    """One dish_metadata CSV row: dish_id, kcal, mass_g, fat, carb, protein,
    then repeating (ingr_id, name, grams, kcal, fat, carb, protein)."""
    dish_id, kcal, mass, fat, carb, protein = row[:6]
    rest = list(row[6:])
    while rest and not rest[-1].strip():
        rest.pop()
    ingredients = [
        {"name": rest[i + 1].strip(), "grams": float(rest[i + 2])}
        for i in range(0, len(rest) - 6, 7)
    ]
    return {
        "dish_id": dish_id.strip(),
        "calories": float(kcal),
        "protein_g": float(protein),
        "carbs_g": float(carb),
        "fat_g": float(fat),
        "grams": float(mass),
        "ingredients": ingredients,
    }


def item_grams(item: dict) -> float | None:
    """An item's grams: a `grams` field when present, else an explicit
    "<n> g" in portion_size_start, else None."""
    for key in ("portion_grams_start", "grams"):
        grams = item.get(key)
        if isinstance(grams, (int, float)) and not isinstance(grams, bool) and grams > 0:
            return float(grams)
    m = _GRAMS_RE.search(str(item.get("portion_size_start") or ""))
    return float(m.group(1)) if m else None


def predicted_totals(items: list[dict]) -> dict:
    """Full-portion macro totals plus total grams (None unless every item has grams)."""
    totals = {k: float(sum((it.get("nutrition_full_portion") or {}).get(k, 0) or 0 for it in items)) for k in MACROS}
    grams = [item_grams(it) for it in items]
    totals["grams"] = sum(grams) if grams and None not in grams else None
    return totals


def _tokens(text: str) -> set[str]:
    return {t.rstrip("s") for t in text.split() if len(t) > 1}


def ingredient_similarity(a: str, b: str) -> float:
    """Best of difflib ratio and token overlap coefficient, so "grilled chicken
    breast" still pairs with Nutrition5k's "chicken"."""
    a, b = normalize_name(a), normalize_name(b)
    ta, tb = _tokens(a), _tokens(b)
    overlap = len(ta & tb) / min(len(ta), len(tb)) if ta and tb else 0.0
    return max(name_similarity(a, b), overlap)


def match_ingredients(pred: list[dict], truth: list[dict], threshold: float = INGREDIENT_MATCH_THRESHOLD) -> list[tuple[dict, dict]]:
    """Greedy best-first one-to-one (pred item, truth ingredient) pairs.
    # ponytail: name matching only; a dish-level item ("burrito") never pairs
    # with its components. Fine for separating portion from lookup error."""
    candidates = sorted(
        ((ingredient_similarity(p.get("dish_name", ""), t["name"]), i, j)
         for i, p in enumerate(pred) for j, t in enumerate(truth)),
        reverse=True,
    )
    used_p, used_t, pairs = set(), set(), []
    for score, i, j in candidates:
        if score < threshold:
            break
        if i in used_p or j in used_t:
            continue
        used_p.add(i)
        used_t.add(j)
        pairs.append((pred[i], truth[j]))
    return pairs


def mae(errors: list[float]) -> float | None:
    return statistics.fmean(abs(e) for e in errors) if errors else None


def mape(pairs: list[tuple[float, float]]) -> float | None:
    """Mean abs percentage error over (true, pred) pairs with true > 0, in %."""
    vals = [abs(p - t) / t * 100 for t, p in pairs if t > 0]
    return statistics.fmean(vals) if vals else None


def score_dish(truth: dict, items: list[dict]) -> dict:
    pred = predicted_totals(items)
    pairs = [
        {"name": t["name"], "pred_name": p.get("dish_name", ""), "true_g": t["grams"], "pred_g": item_grams(p)}
        for p, t in match_ingredients(items, truth["ingredients"])
    ]
    return {
        "dish_id": truth["dish_id"],
        "true": {k: truth[k] for k in (*MACROS, "grams")},
        "pred": pred,
        "abs_err": {k: (abs(pred[k] - truth[k]) if pred[k] is not None else None) for k in (*MACROS, "grams")},
        "n_items": len(items),
        "ingredient_pairs": pairs,
    }


def aggregate(rows: list[dict]) -> dict:
    ok = [r for r in rows if "error" not in r]
    out = {"n_scored": len(ok), "n_failed": len(rows) - len(ok)}
    for k in MACROS:
        out[f"{k}_mae"] = mae([r["pred"][k] - r["true"][k] for r in ok])
    out["calories_mape"] = mape([(r["true"]["calories"], r["pred"]["calories"]) for r in ok])
    g = [r for r in ok if r["pred"]["grams"] is not None]
    out["grams_coverage"] = len(g)
    out["grams_mae"] = mae([r["pred"]["grams"] - r["true"]["grams"] for r in g])
    out["grams_mape"] = mape([(r["true"]["grams"], r["pred"]["grams"]) for r in g])
    ing = [p for r in ok for p in r["ingredient_pairs"]]
    ing_g = [p for p in ing if p["pred_g"] is not None]
    out["ingredient_matches"] = len(ing)
    out["ingredient_matches_with_grams"] = len(ing_g)
    out["ingredient_grams_mae"] = mae([p["pred_g"] - p["true_g"] for p in ing_g])
    out["cost_usd"] = round(sum(r.get("cost_usd") or 0 for r in rows), 4)
    return out


# --- data ---------------------------------------------------------------------------

def fetch(rel_path: str) -> bytes | None:
    """Cached GET of a dataset file; None on 404."""
    local = CACHE_DIR / rel_path
    if local.exists():
        return local.read_bytes()
    for attempt in (1, 2, 3):  # the bucket drops the odd connection
        try:
            with urllib.request.urlopen(BASE_URL + rel_path, timeout=60) as resp:
                data = resp.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        except (urllib.error.URLError, ConnectionError, http.client.HTTPException):
            if attempt == 3:
                raise
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(data)
    return data


def load_metadata() -> dict[str, dict]:
    meta = {}
    for path in METADATA_PATHS:
        for row in csv.reader(io.StringIO(fetch(path).decode("utf-8"))):
            if len(row) >= 6:
                d = parse_metadata_row(row)
                meta[d["dish_id"]] = d
    return meta


# --- run ------------------------------------------------------------------------------

SWEEP = [round(0.30 + 0.05 * i, 2) for i in range(12)]  # 0.30 .. 0.85
RATIOS = [None, 1.25, 1.5, 2.0, 3.0]  # DENSITY_RATIO candidates


def lookup_candidates(items: list[dict]) -> list[list[dict]]:
    """Generic match_food top-k per item (one embeddings call per dish), so
    any threshold can be scored later without calling the network again."""
    from app.services.nutrition_lookup import embed_texts, match_food

    if not items:
        return []
    vectors = embed_texts([str(it.get("dish_name") or "") for it in items])
    return [[{k: v for k, v in row.items() if k != "embedding"} for row in match_food(vec)] for vec in vectors]


def ground_at(items: list[dict], candidates: list[list[dict]], threshold: float, ratio: float | None = None) -> list[dict]:
    """ground_items over cached candidates: the 'vector' is the item's index."""
    from app.services.nutrition_lookup import ground_items

    return ground_items(items, embed=lambda texts: list(range(len(texts))),
                        matcher=lambda i, brand=None, k=5: [] if brand else candidates[i], threshold=threshold,
                        density_ratio=ratio)


def calories_mape_at(dishes: list[dict], meta: dict, threshold: float | None, ratio: float | None = None) -> float | None:
    """kcal MAPE over cached dishes; threshold None = VLM numbers only."""
    pairs = []
    for d in dishes:
        items = d["items"] if threshold is None else ground_at(d["items"], d["candidates"], threshold, ratio)
        pairs.append((meta[d["dish_id"]]["calories"], predicted_totals(items)["calories"]))
    return mape(pairs)


def sweep(dishes: list[dict], meta: dict) -> dict:
    """Pick (threshold, density ratio) on the even-indexed dishes, report it
    on the odd (held-out) half and on all of them."""
    tune, held = dishes[0::2], dishes[1::2]
    grid = {(t, r): calories_mape_at(tune, meta, t, r) for t in SWEEP for r in RATIOS}
    best_t, best_r = min(grid, key=lambda key: grid[key])
    table = {t: grid[(t, best_r)] for t in SWEEP}
    best = best_t
    return {
        "tune_mape_by_threshold": table,
        "tune_mape_by_ratio": {str(r): grid[(best_t, r)] for r in RATIOS},
        "best_threshold": best,
        "best_ratio": best_r,
        "vlm_only": {"tune": calories_mape_at(tune, meta, None), "held_out": calories_mape_at(held, meta, None),
                     "all": calories_mape_at(dishes, meta, None)},
        "grounded": {"tune": table[best], "held_out": calories_mape_at(held, meta, best, best_r),
                     "all": calories_mape_at(dishes, meta, best, best_r)},
    }


def predict(dish_id: str, image: bytes, provider: str) -> dict:
    from app.services.episode_analysis import analyze_all
    from app.services.image import strip_exif_and_compress

    webp, _, _ = strip_exif_and_compress(image)
    result = analyze_all([(datetime.now(timezone.utc), webp)], [provider])[provider]
    if isinstance(result, Exception):
        return {"error": type(result).__name__, "cost_usd": None}
    return {
        "items": [it.model_dump() for it in result.items],
        "cost_usd": result.cost_usd,
        "model": result.model,
        "prompt_version": result.prompt_version,
    }


def run(args) -> dict:
    meta = load_metadata()
    test_ids = sorted({line.strip() for line in fetch(SPLIT_PATH).decode().splitlines() if line.strip()})
    picked, skipped_no_meta, skipped_no_image = [], 0, 0
    for dish_id in test_ids:
        if len(picked) >= args.limit:
            break
        if dish_id not in meta:
            skipped_no_meta += 1
            continue
        image = fetch(IMAGE_PATH.format(dish_id=dish_id))
        if image is None:
            skipped_no_image += 1
            continue
        picked.append((dish_id, image))

    def one(entry):
        dish_id, image = entry
        try:
            p = predict(dish_id, image, args.provider)
        except Exception as e:  # noqa: BLE001 — count, never crash the run
            p = {"error": type(e).__name__, "cost_usd": None}
        if "error" in p:
            return {"dish_id": dish_id, **p}
        row = {"cost_usd": p["cost_usd"], "model": p["model"], "prompt_version": p["prompt_version"]}
        if args.ground:
            try:
                row.update(items=p["items"], candidates=lookup_candidates(p["items"]))
            except Exception as e:  # noqa: BLE001
                return {"dish_id": dish_id, "error": f"lookup:{type(e).__name__}", "cost_usd": p["cost_usd"]}
        return {**score_dish(meta[dish_id], p["items"]), **row}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(one, picked))

    ok = [r for r in rows if "error" not in r]
    summary = aggregate(rows)
    summary.update(
        provider=args.provider,
        model=ok[0]["model"] if ok else None,
        prompt_version=ok[0]["prompt_version"] if ok else None,
        skipped_no_metadata=skipped_no_meta,
        skipped_no_image=skipped_no_image,
        errors=sorted({r["error"] for r in rows if "error" in r}),
    )
    report = {"summary": summary, "dishes": rows}
    if args.ground:
        report["grounding"] = sweep(ok, meta)
    return report


def _f(v, digits=1, suffix=""):
    return "n/a" if v is None else f"{v:.{digits}f}{suffix}"


def render(s: dict) -> str:
    return "\n".join([
        f"Nutrition5k baseline  provider={s['provider']} model={s['model']} prompt={s['prompt_version']}",
        f"dishes scored={s['n_scored']} failed={s['n_failed']} "
        f"(skipped: no metadata={s['skipped_no_metadata']}, no image={s['skipped_no_image']})",
        f"kcal     MAE {_f(s['calories_mae'])}  MAPE {_f(s['calories_mape'], suffix='%')}",
        f"protein  MAE {_f(s['protein_g_mae'])} g",
        f"carbs    MAE {_f(s['carbs_g_mae'])} g",
        f"fat      MAE {_f(s['fat_g_mae'])} g",
        f"grams    MAE {_f(s['grams_mae'])} g  MAPE {_f(s['grams_mape'], suffix='%')}  "
        f"(coverage {s['grams_coverage']}/{s['n_scored']} dishes)",
        f"ingredient grams MAE {_f(s['ingredient_grams_mae'])} g  "
        f"({s['ingredient_matches_with_grams']} pairs with grams / {s['ingredient_matches']} name matches)",
        f"cost ${s['cost_usd']:.4f}",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--limit", type=int, default=150)
    parser.add_argument("--provider", default="openai", choices=["openai", "gemini"])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", help="write the summary and per-dish rows as JSON")
    parser.add_argument("--rescore", help="re-run only the sweep over a previous --ground --out JSON (no model calls)")
    parser.add_argument("--ground", action="store_true",
                        help="also ground items in food_reference and sweep MATCH_THRESHOLD")
    args = parser.parse_args(argv)
    if args.rescore:
        report = json.loads(Path(args.rescore).read_text())
        report["grounding"] = sweep([r for r in report["dishes"] if "error" not in r], load_metadata())
    else:
        report = run(args)
    print(render(report["summary"]))
    if "grounding" in report:
        g = report["grounding"]
        print("threshold sweep (tune half, kcal MAPE): " + "  ".join(
            f"{t:.2f}={_f(v, suffix='%')}" for t, v in g["tune_mape_by_threshold"].items()))
        for label in ("vlm_only", "grounded"):
            print(f"{label:9} tune {_f(g[label]['tune'], suffix='%')}  held-out {_f(g[label]['held_out'], suffix='%')}"
                  f"  all {_f(g[label]['all'], suffix='%')}"
                  + (f"  @ threshold {g['best_threshold']}, density ratio {g['best_ratio']}" if label == "grounded" else ""))
        print("at that threshold, by density ratio: " + "  ".join(
            f"{r}={_f(v, suffix='%')}" for r, v in g["tune_mape_by_ratio"].items()))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
