"""scripts.prune_unattached_photos against a MagicMock client — no network.
Asserts on the query shape, the order (objects before rows), the batching
and that a dry run touches nothing."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, call

import pytest

from scripts.prune_unattached_photos import BATCH_SIZE, build_parser, cutoff_for, main, prune

NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def _client(rows: list[dict]):
    sb = MagicMock()
    select_chain = sb.table.return_value.select.return_value.is_.return_value.is_.return_value.lt.return_value.order.return_value
    select_chain.execute.return_value.data = rows
    select_chain.limit.return_value.execute.return_value.data = rows
    return sb


def _rows(n: int) -> list[dict]:
    return [{"id": f"photo-{i}", "storage_path": f"u/photo-{i}.webp"} for i in range(n)]


def test_cutoff_is_now_minus_days():
    assert cutoff_for(7, NOW) == (NOW - timedelta(days=7)).isoformat()


def test_select_filters_unattached_and_older_than_cutoff():
    sb = _client(_rows(2))

    prune(sb, older_than_days=7, dry_run=True, now=NOW)

    sb.table.assert_called_with("photos")
    tbl = sb.table.return_value
    tbl.select.assert_called_once_with("id, storage_path")
    first_is = tbl.select.return_value.is_
    assert first_is.call_args == call("episode_id", "null")
    second_is = first_is.return_value.is_
    assert second_is.call_args == call("meal_id", "null")
    lt = second_is.return_value.lt
    assert lt.call_args == call("created_at", (NOW - timedelta(days=7)).isoformat())
    lt.return_value.order.assert_called_once_with("created_at")
    lt.return_value.order.return_value.limit.assert_not_called()


def test_limit_is_applied_when_given():
    sb = _client(_rows(1))

    prune(sb, older_than_days=7, dry_run=True, limit=500, now=NOW)

    chain = sb.table.return_value.select.return_value.is_.return_value.is_.return_value.lt.return_value.order.return_value
    chain.limit.assert_called_once_with(500)


def test_dry_run_counts_but_deletes_nothing():
    sb = _client(_rows(3))

    counts = prune(sb, older_than_days=7, dry_run=True, now=NOW)

    assert counts == {"selected": 3, "objects_removed": 0, "rows_deleted": 0, "dry_run": True}
    sb.storage.from_.assert_not_called()
    sb.table.return_value.delete.assert_not_called()


def test_real_run_removes_objects_then_rows_in_one_batch():
    sb = _client(_rows(3))
    order: list[str] = []
    sb.storage.from_.return_value.remove.side_effect = lambda paths: order.append("remove")
    sb.table.return_value.delete.return_value.in_.return_value.execute.side_effect = lambda: order.append("delete")

    counts = prune(sb, older_than_days=7, dry_run=False, now=NOW)

    assert counts == {"selected": 3, "objects_removed": 3, "rows_deleted": 3, "dry_run": False}
    sb.storage.from_.assert_called_once_with("meal-photos")
    sb.storage.from_.return_value.remove.assert_called_once_with(["u/photo-0.webp", "u/photo-1.webp", "u/photo-2.webp"])
    sb.table.return_value.delete.return_value.in_.assert_called_once_with("id", ["photo-0", "photo-1", "photo-2"])
    assert order == ["remove", "delete"]


def test_real_run_batches_by_one_hundred():
    n = 2 * BATCH_SIZE + 5
    sb = _client(_rows(n))

    counts = prune(sb, older_than_days=30, dry_run=False, now=NOW)

    assert counts["selected"] == n and counts["objects_removed"] == n and counts["rows_deleted"] == n
    removes = sb.storage.from_.return_value.remove.call_args_list
    deletes = sb.table.return_value.delete.return_value.in_.call_args_list
    assert [len(c.args[0]) for c in removes] == [BATCH_SIZE, BATCH_SIZE, 5]
    assert [len(c.args[1]) for c in deletes] == [BATCH_SIZE, BATCH_SIZE, 5]
    # Every batch's ids are exactly the ids whose objects were just removed.
    for remove_call, delete_call in zip(removes, deletes):
        assert [p.split("/")[1].removesuffix(".webp") for p in remove_call.args[0]] == delete_call.args[1]


def test_row_without_storage_path_still_has_its_row_deleted():
    sb = _client([{"id": "photo-x", "storage_path": None}, {"id": "photo-y", "storage_path": "u/photo-y.webp"}])

    counts = prune(sb, older_than_days=7, dry_run=False, now=NOW)

    assert counts["objects_removed"] == 1 and counts["rows_deleted"] == 2
    sb.storage.from_.return_value.remove.assert_called_once_with(["u/photo-y.webp"])
    sb.table.return_value.delete.return_value.in_.assert_called_once_with("id", ["photo-x", "photo-y"])


def test_nothing_selected_touches_nothing():
    sb = _client([])

    counts = prune(sb, older_than_days=7, dry_run=False, now=NOW)

    assert counts == {"selected": 0, "objects_removed": 0, "rows_deleted": 0, "dry_run": False}
    sb.storage.from_.assert_not_called()
    sb.table.return_value.delete.assert_not_called()


def test_parser_requires_days_and_main_prints_counts_only(capsys, monkeypatch):
    with pytest.raises(SystemExit):
        build_parser().parse_args([])
    sb = _client(_rows(2))
    monkeypatch.setattr("scripts.prune_unattached_photos.get_supabase_client", lambda: sb)

    assert main(["--older-than-days", "7", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "2 selected" in out and "DRY RUN" in out
    assert "u/photo-0.webp" not in out and "photo-0" not in out  # paths/ids never printed

    with pytest.raises(SystemExit):
        main(["--older-than-days", "0"])
