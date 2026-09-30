"""Seed public.food_reference from USDA FoodData Central (FNDDS survey foods + SR Legacy).

Downloads the two CSV zips from fdc.nal.usda.gov (cached under
logai-server/.cache/usda/), maps each food's nutrients to per-100 g values
with the column names meal_items uses, keeps FNDDS/SR portion weights in
`portions`, embeds the name with text-embedding-3-small (dimensions=512) and
upserts on (source, source_id) with the service-role client.

Idempotent: rows already present with an embedding are skipped (the USDA
releases are frozen), so a re-run only fills gaps.

Usage (from logai-server/):
    .venv/bin/python -m scripts.seed_food_reference --limit 20
    .venv/bin/python -m scripts.seed_food_reference
"""
from __future__ import annotations

import argparse
import csv
import io
import time
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

BASE_URL = "https://fdc.nal.usda.gov/fdc-datasets/"
DATASETS = {
    "usda_fndds": "FoodData_Central_survey_food_csv_2024-10-31.zip",
    "usda_sr": "FoodData_Central_sr_legacy_food_csv_2018-04.zip",
}
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "usda"
EMBED_MODEL = "text-embedding-3-small"
EMBED_DIMS = 512
BATCH = 200  # rows per embeddings call and per upsert; 500 broke the pipe on the REST upsert

# FNDDS food_nutrient.csv keys nutrients by the legacy nutrient_nbr (208),
# SR Legacy by nutrient.id (1008); accept both. Water is grams == ml.
NUTRIENT_IDS = {
    "calories": ("1008", "208"),
    "protein_g": ("1003", "203"),
    "carbs_g": ("1005", "205"),
    "fat_g": ("1004", "204"),
    "fiber_g": ("1079", "291"),
    "sugar_g": ("2000", "269"),
    "sodium_mg": ("1093", "307"),
    "water_ml": ("1051", "255"),
}
_ID_TO_COL = {nid: col for col, ids in NUTRIENT_IDS.items() for nid in ids}


# --- pure helpers -----------------------------------------------------------------

def map_nutrients(amounts: dict[str, str]) -> dict[str, float | None]:
    """{nutrient id or nbr: amount per 100 g} -> {meal_items column: float | None}."""
    out: dict[str, float | None] = {col: None for col in NUTRIENT_IDS}
    for nid, amount in amounts.items():
        col = _ID_TO_COL.get(nid)
        if col and amount not in ("", None):
            out[col] = round(float(amount), 3)
    return out


def portion_desc(row: dict, units: dict[str, str]) -> str:
    """FNDDS fills portion_description; SR Legacy splits it into amount/unit/modifier."""
    if row.get("portion_description"):
        return row["portion_description"].strip()
    unit = units.get(row.get("measure_unit_id", ""), "")
    unit = "" if unit == "undetermined" else unit
    return " ".join(p for p in (row.get("amount", ""), unit, row.get("modifier", "")) if p).strip()


# --- IO ---------------------------------------------------------------------------

def _zip(source: str) -> zipfile.ZipFile:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / DATASETS[source]
    if not path.exists():
        print(f"downloading {DATASETS[source]}")
        urllib.request.urlretrieve(BASE_URL + DATASETS[source], path)
    return zipfile.ZipFile(path)


def _rows(zf: zipfile.ZipFile, name: str):
    member = next(n for n in zf.namelist() if n.endswith("/" + name))
    with zf.open(member) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8"))


def load_source(source: str) -> list[dict]:
    zf = _zip(source)
    foods = {r["fdc_id"]: r["description"].strip() for r in _rows(zf, "food.csv")}
    nutrients: dict[str, dict[str, str]] = defaultdict(dict)
    for r in _rows(zf, "food_nutrient.csv"):
        if r["fdc_id"] in foods and r["nutrient_id"] in _ID_TO_COL:
            nutrients[r["fdc_id"]][r["nutrient_id"]] = r["amount"]
    units = {r["id"]: r["name"] for r in _rows(zf, "measure_unit.csv")}
    portions: dict[str, list[dict]] = defaultdict(list)
    for r in _rows(zf, "food_portion.csv"):
        grams = float(r["gram_weight"] or 0)
        if r["fdc_id"] in foods and grams > 0:
            portions[r["fdc_id"]].append({"desc": portion_desc(r, units), "grams": grams})
    return [
        {"source": source, "source_id": fdc_id, "name": name, "brand": None,
         **map_nutrients(nutrients[fdc_id]), "portions": portions[fdc_id],
         "url": f"https://fdc.nal.usda.gov/food-details/{fdc_id}/nutrients"}
        for fdc_id, name in foods.items()
    ]


def existing_ids(sb, source: str) -> set[str]:
    ids: set[str] = set()
    page = 1000
    while True:
        res = (sb.table("food_reference").select("source_id").eq("source", source)
               .not_.is_("embedding", "null").order("source_id")
               .range(len(ids), len(ids) + page - 1).execute())
        ids.update(r["source_id"] for r in res.data)
        if len(res.data) < page:
            return ids


def embed(oa, texts: list[str]) -> list[list[float]]:
    res = oa.embeddings.create(model=EMBED_MODEL, input=texts, dimensions=EMBED_DIMS)
    return [d.embedding for d in res.data]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, help="rows per source (for testing)")
    args = ap.parse_args()

    from openai import OpenAI

    from app.core.config import settings
    from app.core.supabase import get_supabase_client

    sb = get_supabase_client()
    oa = OpenAI(api_key=settings.openai_api_key)
    for source in DATASETS:
        rows = load_source(source)[: args.limit]
        done = existing_ids(sb, source)
        todo = [r for r in rows if r["source_id"] not in done]
        print(f"{source}: {len(rows)} foods, {len(done)} already seeded, {len(todo)} to upsert")
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            texts = [f"{r['brand']} {r['name']}" if r["brand"] else r["name"] for r in batch]
            for r, vec in zip(batch, embed(oa, texts)):
                r["embedding"] = vec
            for attempt in range(3):  # the REST connection drops now and then; the upsert is idempotent
                try:
                    sb.table("food_reference").upsert(batch, on_conflict="source,source_id").execute()
                    break
                except Exception as e:  # noqa: BLE001
                    if attempt == 2:
                        raise
                    print(f"  upsert retry after {type(e).__name__}")
                    time.sleep(2 * (attempt + 1))
            print(f"  {min(i + BATCH, len(todo))}/{len(todo)}")


if __name__ == "__main__":
    main()
