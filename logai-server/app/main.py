import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.exceptions import (
    PII_BEARING_EXCEPTIONS,
    AppException,
    app_exception_handler,
    unhandled_exception_handler,
)
from app.core.config import settings
from app.core.logging import setup_logging
from app.routers import devices, episodes, profiles, uploads, meals, nutrition
from app.middleware.audit import AuditMiddleware
from app.services.episodes import sweep_stale_episodes

SWEEP_SECONDS = 600


async def _sweep_forever():
    # ponytail: one loop per process; finalize's attempt claim keeps a second
    # replica from double-analyzing. Move to a Railway cron if we scale out.
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            await asyncio.to_thread(sweep_stale_episodes, datetime.now(timezone.utc))
        except Exception as e:
            logging.getLogger(__name__).warning("Stale-episode sweep failed: %s", type(e).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    sweep = asyncio.create_task(_sweep_forever())
    yield
    sweep.cancel()


app = FastAPI(
    title="Log-AI API",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.enable_docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.enable_docs else None,
)

app.add_exception_handler(AppException, app_exception_handler)
# Class-specific first: these are handled without re-raising to the server log.
for _exc_class in PII_BEARING_EXCEPTIONS:
    app.add_exception_handler(_exc_class, unhandled_exception_handler)
# Bare-Exception last resort (Starlette re-raises this one after responding).
app.add_exception_handler(Exception, unhandled_exception_handler)

app.add_middleware(AuditMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(profiles.router)
app.include_router(uploads.router)
app.include_router(meals.router)
app.include_router(nutrition.router)
app.include_router(episodes.router)
app.include_router(devices.router)


@app.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0"}
