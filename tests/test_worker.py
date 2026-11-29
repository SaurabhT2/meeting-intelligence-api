from datetime import UTC, datetime
from time import sleep
from types import SimpleNamespace
from typing import Any

from app.jobs.supabase_repository import ClaimedJob
from app.schemas.transcription import (
    TranscriptionJob,
    TranscriptionSource,
    TranscriptionStatus,
)
from app.worker import runner
from app.worker.processor import ProcessingError, TranscriptionProcessor


def make_claimed() -> ClaimedJob:
    now = datetime.now(UTC)
    return ClaimedJob(
        job=TranscriptionJob(
            job_id="job-1",
            status=TranscriptionStatus.PROCESSING,
            source=TranscriptionSource.WEB_UPLOAD,
            created_at=now,
            updated_at=now,
            meeting_id="00000000-0000-0000-0000-000000000010",
        ),
        owner_id="00000000-0000-0000-0000-000000000001",
        audio_object_path="owner-1/job-1.wav",
        attempt_count=1,
        max_attempts=3,
    )


class FakeRepository:
    def __init__(self, claimed: ClaimedJob | None) -> None:
        self.claimed = claimed
        self.completed: list[tuple[Any, ...]] = []
        self.renewed: list[tuple[Any, ...]] = []
        self.failed: list[tuple[Any, ...]] = []

    def claim_next(self, worker_id: str, lease_seconds: int) -> ClaimedJob | None:
        return self.claimed

    def renew_lease(self, *args: Any) -> None:
        self.renewed.append(args)

    def complete(self, *args: Any) -> None:
        self.completed.append(args)

    def fail(self, *args: Any) -> None:
        self.failed.append(args)


class SuccessfulProcessor(TranscriptionProcessor):
    provider_id = "test-provider"

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        return {"text": "meeting transcript"}


class RetryableProcessor(TranscriptionProcessor):
    provider_id = "test-provider"

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        raise ProcessingError("PROVIDER_TEMPORARY_FAILURE", retryable=True)


def configure_worker(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        runner,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
        ),
    )


def test_worker_completes_successful_job(monkeypatch: Any) -> None:
    configure_worker(monkeypatch)
    repository = FakeRepository(make_claimed())
    worker = runner.JobWorker(repository, SuccessfulProcessor(), "worker-1")

    assert worker.run_once() is True
    assert len(repository.completed) == 1
    assert repository.completed[0][0].job.job_id == "job-1"
    assert repository.completed[0][1:] == (
        "worker-1",
        "test-provider",
        {"text": "meeting transcript"},
    )
    assert repository.failed == []


def test_worker_records_retryable_failure(monkeypatch: Any) -> None:
    configure_worker(monkeypatch)
    repository = FakeRepository(make_claimed())
    worker = runner.JobWorker(repository, RetryableProcessor(), "worker-1")

    assert worker.run_once() is True
    assert len(repository.failed) == 1
    assert repository.failed[0][0].job.job_id == "job-1"
    assert repository.failed[0][1:] == (
        "worker-1",
        "PROVIDER_TEMPORARY_FAILURE",
        True,
        30,
    )


def test_worker_returns_false_when_queue_is_empty(monkeypatch: Any) -> None:
    configure_worker(monkeypatch)
    repository = FakeRepository(None)
    worker = runner.JobWorker(repository, SuccessfulProcessor(), "worker-1")

    assert worker.run_once() is False
    assert repository.completed == []
    assert repository.failed == []


def test_unconfigured_processor_fails_without_audio_path() -> None:
    from app.worker.processor import UnconfiguredTranscriptionProcessor

    claimed = make_claimed()
    claimed = ClaimedJob(
        job=claimed.job,
        owner_id=claimed.owner_id,
        audio_object_path=None,
        attempt_count=1,
        max_attempts=3,
    )

    try:
        UnconfiguredTranscriptionProcessor().process(claimed)
    except ProcessingError as exc:
        assert exc.code == "AUDIO_SOURCE_NOT_CONFIGURED"
        assert exc.retryable is False
    else:
        raise AssertionError("Expected a non-retryable processing error.")


def test_worker_entrypoint_refuses_unconfigured_processor() -> None:
    import pytest

    try:
        runner.run_forever()
    except RuntimeError as exc:
        assert "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY" in str(exc)
    else:
        pytest.fail("Worker must not start with a placeholder processor.")


class SlowProcessor(TranscriptionProcessor):
    provider_id = "test-provider"

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        sleep(0.05)
        return {"text": "finished"}


def test_worker_renews_lease_during_processing(monkeypatch: Any) -> None:
    configure_worker(monkeypatch)
    monkeypatch.setattr(
        runner,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=30,
            worker_heartbeat_seconds=0.01,
            worker_retry_delay_seconds=30,
        ),
    )
    repository = FakeRepository(make_claimed())
    worker = runner.JobWorker(repository, SlowProcessor(), "worker-1")

    assert worker.run_once() is True
    assert repository.renewed
    assert repository.completed


class AutoNotesRepository(FakeRepository):
    def get_auto_notes_preferences(self, owner_id: str) -> dict[str, Any]:
        return {
            "auto_generate_notes": True,
            "default_template_id": "00000000-0000-0000-0000-000000000001",
        }


class FakeNotesQueue:
    def __init__(self) -> None:
        self.enqueued: list[dict[str, Any]] = []

    def enqueue(self, **kwargs: Any) -> dict[str, Any]:
        self.enqueued.append(kwargs)
        return {"id": "notes-job-1", "status": "queued"}


def test_worker_enqueues_notes_after_transcription_when_opted_in(monkeypatch: Any) -> None:
    configure_worker(monkeypatch)
    repository = AutoNotesRepository(make_claimed())
    notes_queue = FakeNotesQueue()
    worker = runner.JobWorker(
        repository,
        SuccessfulProcessor(),
        "worker-1",
        notes_queue=notes_queue,
    )

    assert worker.run_once() is True
    assert len(repository.completed) == 1
    assert notes_queue.enqueued == [
        {
            "owner_id": "00000000-0000-0000-0000-000000000001",
            "meeting_id": "00000000-0000-0000-0000-000000000010",
            "template_id": "00000000-0000-0000-0000-000000000001",
        }
    ]


