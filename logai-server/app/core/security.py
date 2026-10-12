import logging
from datetime import datetime, timezone

import bcrypt
import jwt
from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.core.config import settings
from app.core.exceptions import AppException
from app.core.supabase import get_supabase_client

logger = logging.getLogger(__name__)

# auto_error=False keeps our own 401 bodies; the scheme only feeds Swagger's Authorize button.
_bearer = HTTPBearer(auto_error=False)

_jwks_client: jwt.PyJWKClient | None = None


def _get_jwks_client() -> jwt.PyJWKClient:
    """Lazily build (and cache) the JWKS client so importing this module never
    touches the network. The client caches keys for an hour, so a JWKS fetch
    happens once per hour, not once per request."""
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = jwt.PyJWKClient(
            f"{settings.supabase_url}/auth/v1/.well-known/jwks.json",
            cache_keys=True,
            lifespan=3600,
        )
    return _jwks_client


def verify_jwt(token: str) -> dict:
    """Verify a Supabase JWT and return its payload.

    Supports both legacy HS256 shared-secret projects and modern Supabase
    projects that sign tokens asymmetrically (ES256) and publish their
    public keys via JWKS.
    """
    try:
        header = jwt.get_unverified_header(token)
        alg = header.get("alg")

        if alg == "HS256":
            if not settings.supabase_jwt_secret:
                raise AppException(401, "Invalid or expired token")
            payload = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=["HS256"],
                options={"verify_aud": False},
            )
            return payload

        if alg and alg != "none":
            signing_key = _get_jwks_client().get_signing_key_from_jwt(token)
            decode_kwargs = {"options": {"verify_aud": False}}
            if settings.supabase_jwt_issuer_check:
                decode_kwargs["issuer"] = f"{settings.supabase_url}/auth/v1"
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=["ES256"],
                **decode_kwargs,
            )
            return payload

        raise AppException(401, "Invalid or expired token")
    except AppException:
        raise
    except Exception as e:
        # Covers jwt.PyJWTError (bad signature, expired, wrong issuer, ...),
        # jwt.exceptions.PyJWKClientError, network errors fetching the JWKS,
        # and any other malformed-token surprise. Never leak the reason.
        raise AppException(401, "Invalid or expired token") from e


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Security(_bearer),
) -> dict:
    """FastAPI dependency: extract user from JWT in Authorization header."""
    if creds is None:
        raise AppException(401, "Missing authorization header")
    token = creds.credentials.strip()
    payload = verify_jwt(token)
    user_id = payload.get("sub")
    if not user_id:
        raise AppException(401, "Invalid token payload")
    request.state.user_id = user_id
    return {"id": user_id, "email": payload.get("email", "")}


def resolve_upload_auth(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Security(_bearer),
) -> dict:
    """Resolve either a JWT or a device key to a user dict.
    Device keys are used by necklace hardware that can't do OAuth."""
    token = creds.credentials.strip() if creds else ""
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
        result = (
            sb.table("device_keys")
            .select("id, user_id, device_name, key_hash")
            .eq("is_active", True)
            .execute()
        )
    except Exception as e:
        logger.warning("device_keys lookup failed: %s", type(e).__name__)
        raise AppException(503, "Authentication service unavailable") from e
    for row in result.data or []:
        # We store bcrypt hashes of device keys
        # For performance with few devices this is fine; at scale, use a different scheme
        key_hash = row.get("key_hash")
        if not key_hash:
            continue
        try:
            matched = bcrypt.checkpw(token.encode("utf-8"), key_hash.encode("utf-8"))
        except ValueError as e:
            # Malformed/non-bcrypt hash in the row — skip it, never leak the value.
            logger.debug("device_keys row %s unusable: %s", row.get("id"), type(e).__name__)
            continue
        if matched:
            # Update last_seen on this specific key, not every key the user owns
            sb.table("device_keys").update(
                {"last_seen_at": datetime.now(timezone.utc).isoformat()}
            ).eq("id", row["id"]).execute()
            request.state.user_id = row["user_id"]
            return {"id": row["user_id"], "email": "", "source": "device_key", "device_name": row.get("device_name")}

    raise AppException(401, "Invalid credentials")
