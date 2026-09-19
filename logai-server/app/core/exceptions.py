import logging

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError

logger = logging.getLogger(__name__)

# Exception classes whose messages carry PostgREST/DB payloads (which can echo
# a failing row, i.e. Restricted PII). Handlers registered for a *specific*
# class run inside Starlette's ExceptionMiddleware and are NOT re-raised to
# ServerErrorMiddleware/uvicorn, so the server never logs their traceback.
# The bare-Exception catch-all (which Starlette does re-raise) stays as the
# last resort for everything else.
PII_BEARING_EXCEPTIONS: tuple[type[Exception], ...] = (APIError, httpx.HTTPError)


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
    """Generic 500 for anything that is not an AppException. Registered for the
    PII_BEARING_EXCEPTIONS classes (handled in ExceptionMiddleware, not
    re-raised) and as the bare-Exception catch-all. Only the exception type,
    its optional `.code` attribute and the route are logged — never str(exc)
    or the exception body, which for PostgREST errors can echo the failing
    row (Restricted PII) back to us."""
    logger.error(
        "Unhandled %s (code=%s) on %s %s",
        type(exc).__name__,
        getattr(exc, "code", None),
        request.method,
        request.url.path,
    )
    return JSONResponse(status_code=500, content={"error": "Internal server error"})
