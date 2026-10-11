"""Try the real vision pipeline on a folder of photos (e.g. frames from a camera).

    cd logai-server
    python -m scripts.try_images DIR [--brand NAME] [--no-ground] [--force] [--out FILE.json]

Runs what an upload + finalize would, but touches no database rows:
  1. every photo: EXIF strip + compress, sharpness, then the food gate (gpt-4o-mini)
  2. the photos the gate said YES to are one pretend eating session: blurriest
     dropped, up to EPISODE_MAX_FRAMES sampled, one gpt-4o call over all of them
  3. items are grounded in food_reference (USDA / brand), exactly as finalize does

Spends real API money (cents). --force skips the gate and analyses every photo.
Frames are assumed 10 s apart, in file-name order.
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.config import settings
from app.services.analysis import check_food_present
from app.services.episode_analysis import analyze_episode
from app.services.episodes import _drop_blurriest, sample_indexes
from app.services.image import sharpness_score, strip_exif_and_compress
from app.services.nutrition_lookup import ground_items

EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def gate(path: Path) -> dict:
    data, w, h = strip_exif_and_compress(path.read_bytes())
    return {"file": path.name, "bytes": data, "size": f"{w}x{h}", "sharp": round(sharpness_score(data), 1),
            "gate": check_food_present(data)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--brand", help="brand_hint, as if the wearer were eating at X")
    ap.add_argument("--no-ground", action="store_true", help="show the AI's own numbers only")
    ap.add_argument("--force", action="store_true", help="skip the gate; analyse every photo")
    ap.add_argument("--out", help="write the full result as JSON")
    a = ap.parse_args()

    files = sorted(p for p in Path(a.folder).iterdir() if p.suffix.lower() in EXTS)
    if not files:
        print("no images in", a.folder)
        return 1

    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(gate, files))
    print(f"\n{'photo':28} {'size':>9} {'sharp':>8}  gate")
    for r in rows:
        print(f"{r['file'][:28]:28} {r['size']:>9} {r['sharp']:>8}  {'EATING' if r['gate'] else '-'}")
    food = [r for r in rows if r["gate"] or a.force]
    print(f"\ngate: {sum(r['gate'] for r in rows)} of {len(rows)} photos look like eating")
    if len(food) < 1:
        print("nothing to analyse (use --force to analyse anyway)")
        return 0

    k = settings.episode_max_frames
    kept = _drop_blurriest([{"sharpness": r["sharp"], **r} for r in food], k)
    picked = [kept[i] for i in sample_indexes(len(kept), k)]
    t0 = datetime.now(timezone.utc)
    frames = [(t0 + timedelta(seconds=10 * i), r["bytes"]) for i, r in enumerate(picked)]
    print(f"analysing {len(frames)} frames: {[r['file'] for r in picked]}")

    res = analyze_episode(frames, "openai", total_frames=len(food), brand_hint=a.brand)
    print(f"\nwearer eating: {res.wearer_eating} (confidence {res.wearer_confidence:.2f}) - {res.wearer_evidence}")
    items = [it.model_dump() for it in res.items]
    grounded = items if a.no_ground else ground_items(items, a.brand)

    print(f"\n{'item':26} {'grams':>6} {'eaten':>6} {'AI kcal':>8} {'kcal':>6}  source")
    total = 0
    for raw, g in zip(items, grounded):
        kcal = g["nutrition_consumed"]["calories"]
        total += kcal
        src = g.get("nutrition_source") or "ai estimate"
        ref = f" -> {g['food_ref_name']}" if g.get("food_ref_name") else ""
        print(f"{g['dish_name'][:26]:26} {g.get('portion_grams_start') or 0:>6.0f} {g['consumed_fraction']:>6.2f} "
              f"{raw['nutrition_consumed']['calories']:>8} {kcal:>6}  {src}{ref}")
    print(f"{'TOTAL':26} {'':>6} {'':>6} {sum(i['nutrition_consumed']['calories'] for i in items):>8} {total:>6}")
    print(f"\nmodel {res.model}, prompt {res.prompt_version}, {res.latency_ms} ms, cost ${res.cost_usd}")
    if res.episode_notes:
        print("notes:", res.episode_notes)

    if a.out:
        out = {"gate": [{k2: v for k2, v in r.items() if k2 != "bytes"} for r in rows],
               "analysis": res.parsed(), "grounded": grounded, "cost_usd": res.cost_usd}
        Path(a.out).write_text(json.dumps(out, indent=2, default=str))
        print("wrote", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
