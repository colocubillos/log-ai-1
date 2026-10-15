import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.exceptions import AppException
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from scripts.seed_device_key import generate_key, hash_key, seed

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])

MAX_ACTIVE_DEVICES = 5
CLAIM_TTL = timedelta(minutes=10)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
CODE_LENGTH = 6


class DeviceCreate(BaseModel):
    device_name: str = Field("necklace", min_length=1, max_length=40)


class ClaimBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)


def _active_count(sb, user_id: str) -> int:
    rows = sb.table("device_keys").select("id").eq("user_id", user_id).eq("is_active", True).execute().data
    return len(rows)


@router.get("")
def list_devices(user: dict = Depends(get_current_user)):
    rows = (
        get_supabase_client()
        .table("device_keys")
        .select("id,device_name,is_active,last_seen_at,created_at")
        .eq("user_id", user["id"])
        .eq("is_active", True)
        .execute()
        .data
    )
    return {"devices": rows}


@router.post("", status_code=201)
def create_device(body: DeviceCreate, user: dict = Depends(get_current_user)):
    """Mint a key for the caller's necklace. The plaintext key is returned once; only its hash is stored."""
    if _active_count(get_supabase_client(), user["id"]) >= MAX_ACTIVE_DEVICES:
        raise AppException(409, "Device limit reached")
    key, row_id = seed(user["id"], body.device_name)
    return {"id": row_id, "device_name": body.device_name, "device_key": key}


@router.post("/claim-code", status_code=201)
def create_claim_code(body: DeviceCreate, user: dict = Depends(get_current_user)):
    """Short code the user types into the necklace's setup page.

    The code lives as an inactive device_keys row whose key_hash is the hash of the code; claiming it
    swaps in a real key and activates the row (single use, no extra table).
    """
    sb = get_supabase_client()
    if _active_count(sb, user["id"]) >= MAX_ACTIVE_DEVICES:
        raise AppException(409, "Device limit reached")
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    sb.table("device_keys").insert(
        {"user_id": user["id"], "device_name": body.device_name, "key_hash": hash_key(code), "is_active": False}
    ).execute()
    return {"code": code, "expires_in": int(CLAIM_TTL.total_seconds())}


@router.post("/claim")
def claim_device(body: ClaimBody):
    """Called by the necklace with the code. No login: the code is the credential.

    ponytail: no attempt counter; 32^6 codes + 10 min expiry + bcrypt per pending row.
    Add per-IP throttling if this is ever exposed beyond the beta.
    """
    sb = get_supabase_client()
    cutoff = (datetime.now(timezone.utc) - CLAIM_TTL).isoformat()
    pending = (
        sb.table("device_keys")
        .select("id,key_hash")
        .eq("is_active", False)
        .gte("created_at", cutoff)
        .execute()
        .data
    )
    code = body.code.strip().upper().encode()
    for row in pending:
        if not bcrypt.checkpw(code, row["key_hash"].encode()):
            continue
        key = generate_key()
        # is_active=False in the filter makes the claim single-use even if two requests race
        won = (
            sb.table("device_keys")
            .update({"key_hash": hash_key(key), "is_active": True})
            .eq("id", row["id"])
            .eq("is_active", False)
            .execute()
            .data
        )
        if won:
            return {"device_key": key}
    raise AppException(404, "Invalid or expired code")
