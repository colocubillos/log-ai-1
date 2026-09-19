import logging

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class AppException(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message


async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
    # Generic message — never leak PII in errors
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.message},
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all for anything that is not an AppException (e.g. a PostgREST
    APIError). Only the exception type, its optional `.code` attribute and the
    route are logged — never str(exc) or the exception body, which for
    PostgREST errors can echo the failing row (Restricted PII) back to us."""
    logger.error(
        "Unhandled %s (code=%s) on %s %s",
        type(exc).__name__,
        getattr(exc, "code", None),
        request.method,
        request.url.path,
    )
    return JSONResponse(status_code=500, content={"error": "Internal server error"})
