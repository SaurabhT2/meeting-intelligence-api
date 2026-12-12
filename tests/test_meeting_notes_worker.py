from types import SimpleNamespace
from typing import Any

from app.jobs.meeting_notes_repository import ClaimedMeetingNotesJob
from app.schemas.meeting_notes import MeetingNotes
from app.worker.meeting_notes import MeetingNotesWorker


class FakeQueue:
    def __init__(self, claimed: ClaimedMeetingNotesJob | None) -> None:
        self.claimed = claimed
        self.completed: list[tuple[Any, ...]] = []
        self.failed: list[tuple[Any, ...]] = []
        self.renewed: list[tuple[Any, ...]] = []
        self.saved_intelligence: list[dict[str, Any]] = []
        self.cached_intelligence: dict[str, Any] | None = None
        self.source_fingerprints: list[str] = []

    def get_latest_intelligence(self, owner_id: str, meeting_id: str, source_fingerprint: str):
        self.source_fingerprints.append(source_fingerprint)
        return self.cached_intelligence

    def save_intelligence(self, **kwargs: Any):
        self.saved_intelligence.append(kwargs)
        return {"id": "intelligence-1", "version": 1}

    def claim_next(self, worker_id: str, lease_seconds: int):
        return self.claimed

    def get_human_notes(self, owner_id: str, meeting_id: str):
        return [{"body": "Call out the migration risk.", "start_seconds": None}]

    def get_template(self, owner_id: str, template_id: str):
        assert owner_id == "owner-1"
        return {
            "id": template_id,
            "name": "Project review",
            "prompt": "Focus on risks.",
            "sections": [{"key": "risks", "heading": "Risks"}],
        }

    def renew_lease(self, *args: Any) -> None:
        self.renewed.append(args)

    def complete(self, *args: Any):
        self.completed.append(args)
        return {"status": "succeeded"}

    def fail(self, *args: Any) -> None:
        self.failed.append(args)


class FakeMeetingRepository:
    def get_meeting(self, owner_id: str, meeting_id: str):
        assert owner_id == "owner-1"
        assert meeting_id == "meeting-1"
        return {
            "transcript": "We agreed to launch the pilot.",
            "segments": [{"start": 1, "end": 4, "text": "Launch the pilot"}],
            "speakers": [],
            "transcript_id": "transcript-1",
        }


class FakeNotesService:
    def __init__(self):
        self.model = "qwen2.5:7b"
        self.kwargs: dict[str, Any] = {}
        self.transform_called = False

    def generate_chunked(self, **kwargs: Any):
        self.kwargs = kwargs
        assert "launch the pilot" in kwargs["transcript"].lower()
        return (
            MeetingNotes(
                title="Pilot planning",
                executive_summary="The pilot will launch.",
            ),
            "qwen2.5:7b",
        )

    def transform_intelligence(self, intelligence, template, **kwargs):
        self.transform_called = True
        assert template["name"] == "Project review"
        return intelligence.model_copy(
            update={
                "sections": [
                    {"key": "risks", "heading": "Risks", "items": [{"text": "No risks raised."}]}
                ]
            }
        ), "qwen2.5:7b"


def _claimed():
    return ClaimedMeetingNotesJob(
        job_id="notes-job-1",
        owner_id="owner-1",
        meeting_id="meeting-1",
        requested_model=None,
        attempt_count=1,
        max_attempts=3,
        tone="warm",
        output_language="hi",
    )


def test_notes_worker_persists_structured_notes(monkeypatch):
    from app.worker import meeting_notes

    monkeypatch.setattr(
        meeting_notes,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_notes_chunk_chars=16000,
            meeting_notes_max_chunks=40,
        ),
    )
    queue = FakeQueue(_claimed())
    service = FakeNotesService()
    worker = MeetingNotesWorker(
        queue,
        FakeMeetingRepository(),
        service,
        worker_id="worker-1",
    )

    assert worker.run_once() is True
    assert len(queue.completed) == 1
    assert queue.completed[0][0:2] == ("notes-job-1", "worker-1")
    assert queue.completed[0][2]["title"] == "Pilot planning"
    assert queue.completed[0][2]["generation_tone"] == "warm"
    assert queue.completed[0][2]["generation_language"] == "hi"
    assert service.kwargs["tone"] == "warm"
    assert service.kwargs["output_language"] == "hi"
    assert queue.completed[0][3] == "qwen2.5:7b"
    assert len(queue.saved_intelligence) == 1
    assert queue.saved_intelligence[0]["transcript_id"] == "transcript-1"
    assert len(queue.saved_intelligence[0]["source_fingerprint"]) == 64
    assert service.kwargs["template"] is None
    assert queue.failed == []


def test_notes_worker_marks_empty_transcript_non_retryable(monkeypatch):
    from app.worker import meeting_notes

    monkeypatch.setattr(
        meeting_notes,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_notes_chunk_chars=16000,
            meeting_notes_max_chunks=40,
        ),
    )

    class EmptyMeetingRepository(FakeMeetingRepository):
        def get_meeting(self, owner_id: str, meeting_id: str):
            return {"transcript": "", "segments": [], "speakers": []}

    queue = FakeQueue(_claimed())
    worker = MeetingNotesWorker(
        queue,
        EmptyMeetingRepository(),
        FakeNotesService(),
        worker_id="worker-1",
    )

    assert worker.run_once() is True
    assert queue.failed[0][0:3] == (
        "notes-job-1",
        "worker-1",
        "MEETING_TRANSCRIPT_EMPTY",
    )
    assert queue.failed[0][3] is False


def test_notes_worker_retries_model_validation_errors(monkeypatch):
    from app.worker import meeting_notes

    monkeypatch.setattr(
        meeting_notes,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_notes_chunk_chars=16000,
            meeting_notes_max_chunks=40,
        ),
    )

    class InvalidModelResponse:
        def generate_chunked(self, **kwargs: Any):
            raise ValueError("Model returned malformed JSON")

    queue = FakeQueue(_claimed())
    worker = MeetingNotesWorker(
        queue, FakeMeetingRepository(), InvalidModelResponse(), worker_id="worker-1"
    )

    assert worker.run_once() is True
    assert queue.failed[0][2] == "Model returned malformed JSON"
    assert queue.failed[0][3] is True


def test_worker_reuses_canonical_intelligence_for_new_template(monkeypatch):
    from app.worker import meeting_notes

    monkeypatch.setattr(
        meeting_notes,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_notes_chunk_chars=16000,
            meeting_notes_max_chunks=40,
        ),
    )
    queue = FakeQueue(
        ClaimedMeetingNotesJob(
            job_id="notes-job-2",
            owner_id="owner-1",
            meeting_id="meeting-1",
            requested_model=None,
            attempt_count=1,
            max_attempts=3,
            template_id="template-1",
        )
    )
    queue.cached_intelligence = {
        "content": {
            "title": "Canonical intelligence",
            "executive_summary": "The pilot will launch.",
            "key_points": [{"text": "Pilot approved", "start_seconds": 12}],
        },
        "generated_by": "qwen2.5:7b",
    }
    service = FakeNotesService()
    worker = MeetingNotesWorker(
        queue,
        FakeMeetingRepository(),
        service,
        worker_id="worker-1",
    )

    assert worker.run_once() is True
    assert service.kwargs == {}
    assert service.transform_called is True
    assert queue.saved_intelligence == []
    assert queue.completed[0][2]["title"] == "Canonical intelligence"
    assert queue.completed[0][2]["sections"][0]["key"] == "risks"



def test_cache_fingerprint_changes_when_generation_tone_changes(monkeypatch):
    from app.worker import meeting_notes

    monkeypatch.setattr(
        meeting_notes,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_notes_chunk_chars=16000,
            meeting_notes_max_chunks=40,
        ),
    )

    fingerprints = []
    for tone in ("warm", "executive"):
        claimed = ClaimedMeetingNotesJob(
            job_id=f"notes-job-{tone}",
            owner_id="owner-1",
            meeting_id="meeting-1",
            requested_model=None,
            attempt_count=1,
            max_attempts=3,
            tone=tone,
            output_language="en",
        )
        queue = FakeQueue(claimed)
        worker = MeetingNotesWorker(
            queue,
            FakeMeetingRepository(),
            FakeNotesService(),
            worker_id="worker-1",
        )
        assert worker.run_once() is True
        fingerprints.append(queue.source_fingerprints[0])

    assert fingerprints[0] != fingerprints[1]
