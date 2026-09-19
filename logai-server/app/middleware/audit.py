"""Audit middleware — logs every API request to audit_log table."""
import logging
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from app.core.supabase import get_supabase_client

logger = logging.getLogger(__name__)

# Routes that access confidential+ data
AUDITED_PREFIXES = ("/api/v1/meals", "/api/v1/profiles", "/api/v1/nutrition", "/api/v1/uploads")


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        # Only audit confidential routes
        path = request.url.path
        if not any(path.startswith(p) for p in AUDITED_PREFIXES):
            return response

        # Extract user from already-processed auth (best effort)
        user_id = getattr(request.state, "user_id", None)

        try:
            action = {
                "GET": "read",
                "POST": "create",
                "PATCH": "update",
                "PUT": "update",
                "DELETE": "delete",
            }.get(request.method, "read")

            sb = get_supabase_client()
            sb.table("audit_log").insert({
                "user_id": user_id,
                "action": action,
                "table_name": path.split("/")[3] if len(path.split("/")) > 3 else "unknown",
                "ip_address": request.client.host if request.client else None,
                "user_agent": request.headers.get("user-agent"),
            }).execute()
        except Exception as e:
            logger.warning(f"Audit log failed: {e}")

        return response
