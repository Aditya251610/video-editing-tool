from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import traceback

from app.core.config import get_settings
from app.core.logger import get_logger

# Import routers
from app.api.upload import router as upload_router
from app.api.jobs import router as jobs_router
from app.api.edits import clip_router, emotion_router, highlights_router, voice_router

settings = get_settings()
logger = get_logger("main")


def create_app() -> FastAPI:
    app = FastAPI(title="AetherEdit", version="0.1.0")

    # CORS
    origins = getattr(settings, "CORS_ORIGINS", []) or []
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Include routers under /api
    app.include_router(upload_router, prefix="/api")
    app.include_router(jobs_router, prefix="/api")
    app.include_router(clip_router, prefix="/api")
    app.include_router(emotion_router, prefix="/api")
    app.include_router(highlights_router, prefix="/api")
    app.include_router(voice_router, prefix="/api")

    @app.get("/health")
    async def health_check():
        return {"status": "ok"}

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        tb = traceback.format_exc()
        logger.error(f"Unhandled exception: {exc}\n{tb}")
        return JSONResponse(status_code=500, content={"error": "internal_server_error"})

    @app.on_event("startup")
    async def on_startup():
        logger.info("Starting AetherEdit API")
        logger.info(f"CORS origins: {origins}")

    @app.on_event("shutdown")
    async def on_shutdown():
        logger.info("Shutting down AetherEdit API")

    return app


app = create_app()

