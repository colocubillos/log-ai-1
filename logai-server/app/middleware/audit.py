"""Audit middleware — logs every API request to audit_log table."""
import logging
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from app.core.supabase import get_supabase_client

logger = logging.getLogger(__name__)

# Routes that access confidential+ data
AUDITED_PREFIXES = (
    "/api/v1/meals",
    "/api/v1/profiles",
    "/api/v1/nutrition",
    "/api/v1/uploads",
    "/api/v1/episodes",
)
# Machine-to-machine routes under an audited prefix that carry no user data;
# auditing them every few minutes would only drown the log in cron noise.
UNAUDITED_PATHS = ("/api/v1/episodes/close-stale",)


def _write_audit_row(user_id, action, table_name, ip_address, user_agent):
    """Sync insert — run off the event loop via run_in_threadpool."""
    sb = get_supabase_client()
    sb.table("audit_log").insert({
        "user_id": user_id,
        "action": action,
        "table_name": table_name,
        "ip_address": ip_address,
        "user_agent": user_agent,
    }).execute()


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        # Only audit confidential routes
        path = request.url.path
        if path in UNAUDITED_PATHS or not any(path.startswith(p) for p in AUDITED_PREFIXES):
            return response

        # Extract user from already-processed auth (best effort)
        user_id = getattr(request.state, "user_id", None)

        action = {
            "GET": "read",
            "POST": "create",
            "PATCH": "update",
            "PUT": "update",
            "DELETE": "delete",
        }.get(request.method, "read")
        table_name = path.split("/")[3] if len(path.split("/")) > 3 else "unknown"
        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")

        try:
            await run_in_threadpool(
                _write_audit_row, user_id, action, table_name, ip_address, user_agent
            )
        except Exception as e:
            logger.warning("Audit log failed: %s", type(e).__name__)

        return response
