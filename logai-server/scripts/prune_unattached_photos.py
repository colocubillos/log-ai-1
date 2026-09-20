"""Delete necklace frames that never joined an eating episode or a meal.

Every necklace frame is uploaded to Storage and gets a `photos` row before
the food gate runs; frames the gate rejects stay behind with
`episode_id IS NULL AND meal_id IS NULL`. Nothing ever reads them again, so
they are pure storage growth — and, since they show whatever was in front of
the wearer, a privacy liability. This script removes the ones older than
`--older-than-days`: Storage objects first (in batches of 100), then the rows.

It prints counts only — never storage paths or ids.

Usage (from logai-server/):
    .venv/bin/python -m scripts.prune_unattached_photos --older-than-days 7 --dry-run
    .venv/bin/python -m scripts.prune_unattached_photos --older-than-days 7
    .venv/bin/python -m scripts.prune_unattached_photos --older-than-days 7 --limit 500
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone

from app.core.supabase import get_supabase_client
from app.utils.storage import MEAL_PHOTOS_BUCKET

PHOTOS_TABLE = "photos"
# Storage's remove() takes a list of paths; keep each request modest.
BATCH_SIZE = 100


def _chunks(values: list, size: int = BATCH_SIZE):
    for i in range(0, len(values), size):
        yield values[i:i + size]


def cutoff_for(older_than_days: int, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return (now - timedelta(days=older_than_days)).isoformat()


def select_unattached(sb, cutoff: str, limit: int | None) -> list[dict]:
    """photos rows with no episode and no meal, created before `cutoff`,
    oldest first."""
    query = (
        sb.table(PHOTOS_TABLE)
        .select("id, storage_path")
        .is_("episode_id", "null")
        .is_("meal_id", "null")
        .lt("created_at", cutoff)
        .order("created_at")
    )
    if limit:
        query = query.limit(limit)
    res = query.execute()
    return list(res.data or [])


def prune(sb, older_than_days: int, dry_run: bool, limit: int | None = None, now: datetime | None = None) -> dict:
    """Returns {"selected", "objects_removed", "rows_deleted", "dry_run"}.

    Objects are removed before their rows so an interrupted run leaves rows
    that point at nothing (harmless, re-selected next time) rather than
    orphaned objects nobody can find."""
    rows = select_unattached(sb, cutoff_for(older_than_days, now), limit)
    counts = {"selected": len(rows), "objects_removed": 0, "rows_deleted": 0, "dry_run": dry_run}
    if dry_run or not rows:
        return counts

    bucket = sb.storage.from_(MEAL_PHOTOS_BUCKET)
    for chunk in _chunks(rows):
        paths = [str(row["storage_path"]) for row in chunk if row.get("storage_path")]
        if paths:
            bucket.remove(paths)
            counts["objects_removed"] += len(paths)
        ids = [str(row["id"]) for row in chunk]
        sb.table(PHOTOS_TABLE).delete().in_("id", ids).execute()
        counts["rows_deleted"] += len(ids)
    return counts


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.prune_unattached_photos",
        description="Delete photos that never joined an episode or a meal.",
    )
    parser.add_argument("--older-than-days", type=int, required=True, help="only photos created before now - N days")
    parser.add_argument("--dry-run", action="store_true", help="count only; delete nothing")
    parser.add_argument("--limit", type=int, default=None, help="cap the number of photos handled in this run")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.older_than_days < 1:
        raise SystemExit("--older-than-days must be at least 1")
    if args.limit is not None and args.limit < 1:
        raise SystemExit("--limit must be at least 1")

    counts = prune(get_supabase_client(), args.older_than_days, args.dry_run, args.limit)
    mode = "DRY RUN — nothing deleted" if counts["dry_run"] else "deleted"
    print(f"unattached photos older than {args.older_than_days} day(s): {counts['selected']} selected ({mode})")
    if not counts["dry_run"]:
        print(f"storage objects removed: {counts['objects_removed']}")
        print(f"photos rows deleted:     {counts['rows_deleted']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
