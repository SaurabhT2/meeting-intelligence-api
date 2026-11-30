from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    account,
    agents,
    assistant_jobs,
    calendar,
    commitments,
    executive_insights,
    executive_memory,
    health,
    integrations,
    library,
    locations,
    mcp,
    meeting_assistant,
    meetings,
    notes_templates,
    notifications,
    transcriptions,
    v1,
    workflows,
)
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
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
            max_age=600,
        )
    application.include_router(health.router)
    application.include_router(
        meeting_assistant.router,
        prefix=f"{settings.api_v1_prefix}/assistant",
    )
    application.include_router(
        assistant_jobs.router,
        prefix=f"{settings.api_v1_prefix}/assistant",
    )
    application.include_router(library.router, prefix=f"{settings.api_v1_prefix}/library")
    application.include_router(locations.router, prefix=f"{settings.api_v1_prefix}/locations")
    application.include_router(
        notes_templates.router,
        prefix=f"{settings.api_v1_prefix}/notes/templates",
    )
    application.include_router(v1.router, prefix=settings.api_v1_prefix)
    application.include_router(account.router, prefix=settings.api_v1_prefix)
    application.include_router(
        commitments.router,
        prefix=f"{settings.api_v1_prefix}/commitments",
    )
    application.include_router(
        executive_memory.router,
        prefix=f"{settings.api_v1_prefix}/memory",
    )
    application.include_router(
        executive_insights.router,
        prefix=f"{settings.api_v1_prefix}/memory",
    )
    application.include_router(
        workflows.router,
        prefix=f"{settings.api_v1_prefix}/workflows",
    )
    application.include_router(
        agents.router,
        prefix=f"{settings.api_v1_prefix}/agents",
    )
    application.include_router(
        notifications.router,
        prefix=f"{settings.api_v1_prefix}/notifications",
    )
    application.include_router(
        integrations.router,
        prefix=f"{settings.api_v1_prefix}/integrations",
    )
    application.include_router(
        calendar.router,
        prefix=f"{settings.api_v1_prefix}/calendar",
    )
    application.include_router(
        mcp.router,
        prefix=f"{settings.api_v1_prefix}/mcp",
    )
    application.include_router(
        transcriptions.router,
        prefix=f"{settings.api_v1_prefix}/transcriptions",
    )
    application.include_router(
        meetings.router,
        prefix=f"{settings.api_v1_prefix}/meetings",
    )
    # Per-meeting Q&A is mounted under /assistant/meetings/{meeting_id}/ask.
    return application


app = create_app()
