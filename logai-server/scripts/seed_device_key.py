"""Generate a device key for a necklace and store its bcrypt hash in Supabase.

The plaintext key is printed exactly once — the caller must copy it into the
necklace's `secrets.h` (as `DEVICE_KEY`) immediately. It is never stored or
logged anywhere; only its bcrypt hash lives in `device_keys.key_hash`.

Usage:
    cd logai-server && .venv/bin/python -m scripts.seed_device_key --user-id <uuid>
    cd logai-server && .venv/bin/python -m scripts.seed_device_key --user-id <uuid> --device-name necklace-1
"""

import argparse
import secrets

import bcrypt

from app.core.supabase import get_supabase_client


def generate_key() -> str:
    """Return a new random device key, e.g. 'lg_AbCdEf...'."""
    return "lg_" + secrets.token_urlsafe(24)


def hash_key(key: str) -> str:
    """Return the bcrypt hash of a device key, as a string."""
    return bcrypt.hashpw(key.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def seed(user_id: str, device_name: str) -> tuple[str, str]:
    """Generate a device key, hash it, and insert a device_keys row.

    Returns (plaintext_key, row_id). The plaintext key is not stored anywhere
    except the return value — only its hash is written to the database.
    """
    key = generate_key()
    key_hash = hash_key(key)

    sb = get_supabase_client()
    result = (
        sb.table("device_keys")
        .insert(
            {
                "user_id": user_id,
                "device_name": device_name,
                "key_hash": key_hash,
                "is_active": True,
            }
        )
        .execute()
    )
    row_id = result.data[0]["id"]
    return key, row_id


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed a device_keys row and print the plaintext key once."
    )
    parser.add_argument("--user-id", required=True, help="UUID of the owning user")
    parser.add_argument(
        "--device-name", default="necklace-1", help="Label for this device (default: necklace-1)"
    )
    args = parser.parse_args()

    key, row_id = seed(args.user_id, args.device_name)

    print(f'DEVICE_KEY="{key}"')
    print(f"device_keys row id: {row_id}")
    print("This key is shown once; store it in secrets.h now.")


if __name__ == "__main__":
    main()
