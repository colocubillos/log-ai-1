from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.exceptions import AppException
from app.core.security import get_current_user
from app.core.supabase import get_supabase_client
from scripts.seed_device_key import seed

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])

MAX_ACTIVE_DEVICES = 5


class DeviceCreate(BaseModel):
    device_name: str = Field("necklace", min_length=1, max_length=40)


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
    active = (
        get_supabase_client()
        .table("device_keys")
        .select("id")
        .eq("user_id", user["id"])
        .eq("is_active", True)
        .execute()
        .data
    )
    if len(active) >= MAX_ACTIVE_DEVICES:
        raise AppException(409, "Device limit reached")
    key, row_id = seed(user["id"], body.device_name)
    return {"id": row_id, "device_name": body.device_name, "device_key": key}
