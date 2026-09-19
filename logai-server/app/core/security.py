import logging
from datetime import datetime, timezone

import bcrypt
from fastapi import Depends, Header, Request
from jose import jwt, JWTError
from app.core.config import settings
from app.core.exceptions import AppException
from app.core.supabase import get_supabase_client

logger = logging.getLogger(__name__)


def verify_jwt(token: str) -> dict:
    """Verify a Supabase JWT and return its payload."""
    try:
        payload = jwt.decode(token, settings.supabase_jwt_secret, algorithms=["HS256"], options={"verify_aud": False})
        return payload
    except JWTError as e:
        raise AppException(401, "Invalid or expired token") from e


def get_current_user(request: Request, authorization: str = Header(default="")) -> dict:
    """FastAPI dependency: extract user from JWT in Authorization header."""
    if not authorization.lower().startswith("bearer "):
        raise AppException(401, "Missing authorization header")
    token = authorization[7:].strip()
    payload = verify_jwt(token)
    user_id = payload.get("sub")
    if not user_id:
        raise AppException(401, "Invalid token payload")
    request.state.user_id = user_id
    return {"id": user_id, "email": payload.get("email", "")}


def resolve_upload_auth(request: Request, authorization: str = Header(default="")) -> dict:
    """Resolve either a JWT or a device key to a user dict.
    Device keys are used by necklace hardware that can't do OAuth."""
    token = authorization.replace("Bearer ", "").strip() if authorization else ""
    if not token:
        raise AppException(401, "Missing authorization")

    # Try JWT first
    try:
        payload = verify_jwt(token)
        request.state.user_id = payload["sub"]
        return {"id": payload["sub"], "email": payload.get("email", ""), "source": "jwt"}
    except AppException:
        pass

    # Fall back to device key lookup
    sb = get_supabase_client()
    # Hash the incoming key and compare against stored hashes
    try:
        result = sb.table("device_keys").select("user_id, device_name").eq("is_active", True).execute()
    except Exception as e:
        logger.warning("device_keys lookup failed: %s", type(e).__name__)
        raise AppException(503, "Authentication service unavailable") from e
    for row in result.data:
        # We store bcrypt hashes of device keys
        # For performance with few devices this is fine; at scale, use a different scheme
        try:
            if bcrypt.checkpw(token.encode("utf-8"), row.get("key_hash", "").encode("utf-8")):
                # Update last_seen
                sb.table("device_keys").update(
                    {"last_seen_at": datetime.now(timezone.utc).isoformat()}
                ).eq("user_id", row["user_id"]).execute()
                request.state.user_id = row["user_id"]
                return {"id": row["user_id"], "email": "", "source": "device_key", "device_name": row.get("device_name")}
        except Exception:
            continue

    raise AppException(401, "Invalid credentials")
