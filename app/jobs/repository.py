from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from app.schemas.transcription import (
    TranscriptionCreate,
    TranscriptionJob,
    TranscriptionStatus,
)


@dataclass(frozen=True)
class StoredJob:
    owner_id: str
    job: TranscriptionJob


class JobRepository:
    """Repository contract for owner-scoped transcription jobs."""

    def create(
        self,
        owner_id: str,
        payload: TranscriptionCreate,
        idempotency_key: str | None = None,
    ) -> TranscriptionJob:
        raise NotImplementedError

    def get(self, owner_id: str, job_id: str) -> TranscriptionJob | None:
        raise NotImplementedError

    def cancel(self, owner_id: str, job_id: str) -> TranscriptionJob | None:
        raise NotImplementedError


class InMemoryJobRepository(JobRepository):
    """Process-local adapter for development and tests; not durable across restarts."""

    def __init__(self) -> None:
        self._jobs: dict[str, StoredJob] = {}
        self._idempotency: dict[tuple[str, str], str] = {}
        self._lock = RLock()

    def create(
        self,
        owner_id: str,
        payload: TranscriptionCreate,
        idempotency_key: str | None = None,
    ) -> TranscriptionJob:
        with self._lock:
            if idempotency_key:
                existing_id = self._idempotency.get((owner_id, idempotency_key))
                if existing_id:
                    return self._jobs[existing_id].job.model_copy(deep=True)

            now = datetime.now(timezone.utc)
            job = TranscriptionJob(
                job_id=str(uuid4()),
                status=TranscriptionStatus.QUEUED,
                source=payload.source,
                created_at=now,
                updated_at=now,
            )
            self._jobs[job.job_id] = StoredJob(owner_id=owner_id, job=job)
            if idempotency_key:
                self._idempotency[(owner_id, idempotency_key)] = job.job_id
            return job.model_copy(deep=True)

    def get(self, owner_id: str, job_id: str) -> TranscriptionJob | None:
        with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.owner_id != owner_id:
                return None
            return stored.job.model_copy(deep=True)

    def cancel(self, owner_id: str, job_id: str) -> TranscriptionJob | None:
        with self._lock:
            stored = self._jobs.get(job_id)
            if stored is None or stored.owner_id != owner_id:
                return None
            if stored.job.status == TranscriptionStatus.QUEUED:
                updated = stored.job.model_copy(
                    update={
                        "status": TranscriptionStatus.CANCELLED,
                        "updated_at": datetime.now(timezone.utc),
                    }
                )
                self._jobs[job_id] = StoredJob(owner_id=owner_id, job=updated)
                return updated.model_copy(deep=True)
            return stored.job.model_copy(deep=True)
