import logging

from fastapi import APIRouter

from app.core.config import get_settings
from app.jobs.worker_heartbeat_repository import WorkerHeartbeatRepository
from app.schemas.common import HealthResponse, WorkerHealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", response_model=HealthResponse)
def liveness() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready", response_model=HealthResponse)
def readiness() -> HealthResponse:
    # Dependency probes remain separate from process liveness.
    return HealthResponse(status="ready")


@router.get("/worker", response_model=WorkerHealthResponse)
def worker_health() -> WorkerHealthResponse:
    """Return a minimal liveness signal for the private local inference worker."""
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        return WorkerHealthResponse(status="unknown")

    try:
        repository = WorkerHeartbeatRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        result = repository.get_status(settings.worker_status_stale_after_seconds)
        return WorkerHealthResponse(**result)
    except Exception:
        # A telemetry failure must not turn the API health endpoint into a 500.
        logger.exception("Unable to read local worker heartbeat")
        return WorkerHealthResponse(status="unknown")
