"""scripts.seed_device_key: key generation, hashing, and DB insert shape."""
from unittest.mock import MagicMock, patch

import bcrypt

from scripts.seed_device_key import generate_key, hash_key, seed


def test_generate_key_prefix_and_length():
    key1 = generate_key()
    key2 = generate_key()

    assert key1.startswith("lg_")
    assert len(key1) >= 30
    assert key1 != key2


def test_hash_key_verifies_with_checkpw():
    key = generate_key()
    key_hash = hash_key(key)

    assert bcrypt.checkpw(key.encode("utf-8"), key_hash.encode("utf-8"))


def test_seed_inserts_hash_not_plaintext():
    sb = MagicMock()
    sb.table.return_value.insert.return_value.execute.return_value.data = [
        {"id": "row-id-1"}
    ]

    with patch("scripts.seed_device_key.get_supabase_client", return_value=sb):
        key, row_id = seed("user-id-1", "necklace-1")

    assert row_id == "row-id-1"

    sb.table.assert_called_once_with("device_keys")
    insert_call = sb.table.return_value.insert
    insert_call.assert_called_once()
    payload = insert_call.call_args.args[0]

    assert payload["user_id"] == "user-id-1"
    assert payload["device_name"] == "necklace-1"
    assert payload["is_active"] is True
    assert bcrypt.checkpw(key.encode("utf-8"), payload["key_hash"].encode("utf-8"))

    # The plaintext key must never appear anywhere in the insert call args.
    assert key not in repr(insert_call.call_args)
