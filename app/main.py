import logging
import re
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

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
    local_worker,
    locations,
    mcp,
    meeting_assistant,
    meeting_capture,
    meetings,
    notes_templates,
    notifications,
    privacy,
    transcriptions,
    translations,
    v1,
    workflows,
)
from app.core.config import get_settings

logger = logging.getLogger(__name__)
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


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

    @application.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        supplied = request.headers.get("x-request-id", "")
        request_id = supplied if REQUEST_ID_PATTERN.fullmatch(supplied) else str(uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @application.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            message = str(detail.get("message") or "Request failed.")
            code = str(detail.get("code") or f"HTTP_{exc.status_code}")
        elif isinstance(detail, str):
            message = detail
            code = f"HTTP_{exc.status_code}"
        else:
            message = "Request failed."
            code = f"HTTP_{exc.status_code}"
        retryable = exc.status_code >= 500 or exc.status_code in {408, 425, 429}
        request_id = getattr(request.state, "request_id", str(uuid4()))
        return JSONResponse(
            status_code=exc.status_code,
            headers={"X-Request-ID": request_id},
            content={
                "detail": detail,
                "error": {"code": code, "message": message, "retryable": retryable},
                "request_id": request_id,
            },
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        request_id = getattr(request.state, "request_id", str(uuid4()))
        details = [
            {
                "location": [str(part) for part in error.get("loc", [])],
                "message": str(error.get("msg", "Invalid value.")),
                "type": str(error.get("type", "validation_error")),
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            headers={"X-Request-ID": request_id},
            content={
                "detail": details,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "retryable": False,
                },
                "request_id": request_id,
            },
        )

    @application.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        request_id = getattr(request.state, "request_id", str(uuid4()))
        logger.error(
            "Unhandled API exception request_id=%s",
            request_id,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return JSONResponse(
            status_code=500,
            headers={"X-Request-ID": request_id},
            content={
                "detail": "Internal server error.",
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "The request could not be completed.",
                    "retryable": True,
                },
                "request_id": request_id,
            },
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
            expose_headers=["X-Request-ID"],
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
    application.include_router(local_worker.router, prefix=f"{settings.api_v1_prefix}/local-worker")
    application.include_router(locations.router, prefix=f"{settings.api_v1_prefix}/locations")
    application.include_router(
        notes_templates.router,
        prefix=f"{settings.api_v1_prefix}/notes/templates",
    )
    application.include_router(v1.router, prefix=settings.api_v1_prefix)
    application.include_router(account.router, prefix=settings.api_v1_prefix)
    application.include_router(privacy.router, prefix=f"{settings.api_v1_prefix}/privacy")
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
        meeting_capture.router,
        prefix=f"{settings.api_v1_prefix}/meeting-capture",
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
        translations.router,
        prefix=f"{settings.api_v1_prefix}/meetings",
    )
    application.include_router(
        meetings.router,
        prefix=f"{settings.api_v1_prefix}/meetings",
    )
    return application


app = create_app()
