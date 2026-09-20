from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.exceptions import (
    PII_BEARING_EXCEPTIONS,
    AppException,
    app_exception_handler,
    unhandled_exception_handler,
)
from app.core.logging import setup_logging
from app.routers import episodes, profiles, uploads, meals, nutrition
from app.middleware.audit import AuditMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    yield


app = FastAPI(
    title="Log-AI API",
    version="2.0.0",
    lifespan=lifespan,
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
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(profiles.router)
app.include_router(uploads.router)
app.include_router(meals.router)
app.include_router(nutrition.router)
app.include_router(episodes.router)


@app.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0"}
