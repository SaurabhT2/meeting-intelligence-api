from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app.api import account, health, meetings, transcriptions, v1
from app.core.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version="0.8.0",
        description="Shared backend for Transcribe AI web and Android clients.",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    allowed_origins = [
        origin.strip() for origin in settings.cors_allowed_origins.split(",") if origin.strip()
    ]
    if allowed_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "X-Client-Info",
                "Apikey",
                "X-Supabase-Api-Version",
            ],
            max_age=600,
        )
    @application.options("/{full_path:path}", include_in_schema=False)
    async def options_fallback(full_path: str) -> Response:
        """Answer non-preflight OPTIONS probes without falling through to a 405."""
        return Response(status_code=204)

    application.include_router(health.router)
    application.include_router(v1.router, prefix=settings.api_v1_prefix)
    application.include_router(account.router, prefix=settings.api_v1_prefix)
    application.include_router(
        transcriptions.router,
        prefix=f"{settings.api_v1_prefix}/transcriptions",
    )
    application.include_router(
        meetings.router,
        prefix=f"{settings.api_v1_prefix}/meetings",
    )
    return application


app = create_app()
